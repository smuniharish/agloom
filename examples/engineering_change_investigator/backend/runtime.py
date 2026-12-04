"""Composition of the investigator: stores, MCP servers, policy, and the agent.

`open_runtime` owns everything it starts and stops it in reverse order. The
production runtime persists in PostgreSQL; tests compose the same runtime with
in-memory stores and in-process MCP servers.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from agentbarrier.runtime import PostgresRuntimeStore, RuntimePolicy, RuntimeStore
from agxai import ProvenanceStore, Registry, XAIRuntime
from behaviorweave import BehaviorEngine, BehaviorStateStore, InterventionType
from behaviorweave import PolicyRule as BehaviorRule
from behaviorweave.integrations.langchain import BehaviorWeaveMiddleware
from contextsage import (
    AnalysisConfig,
    BudgetConfig,
    ContextSageConfig,
    ModelBudget,
    ReductionConfig,
)
from contextsage.integrations.langchain import (
    IntelligentSummarizationMiddleware,
    LangChainMiddlewareConfig,
    LangChainSummaryModel,
    LangChainTokenCounter,
)
from feedback_manager import FeedbackManager
from feedback_manager.contracts.store import FeedbackStore
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_ollama import OllamaEmbeddings
from langchain_openai import ChatOpenAI
from mcp_capability_router import (
    CapabilityRegistry,
    MCPRuntime,
    RefreshPolicy,
    RegisterServerRequest,
    ResiliencePolicy,
    RuntimeConfig,
)
from refresh_engine import (
    RefreshEngine,
    RefreshEngineConfig,
    RefreshRequest,
    StateStore,
)

from agloom import (
    Agent,
    AgentConfig,
    CapabilityConfig,
    CapabilityDescriptor,
    CapabilityFilter,
    CapabilityKind,
    DefaultCapabilityRouter,
    ExecutionLimits,
    ObservabilityConfig,
    TopologyConfig,
    behavior_signals,
    create_agent,
)

from .evidence import (
    EvidenceIndex,
    EvidenceReranker,
    EvidenceRetriever,
    EvidenceStore,
    IndexOperation,
    WorkspaceSource,
    evidence_search_tool,
)
from .governance import RELEASE_DECISION, policy_manager, runtime_policy
from .investigator import SYSTEM_PROMPT, InvestigationRecords, Investigator
from .mcp_servers import FILESYSTEM, server_targets
from .observability import AppTelemetry, start_telemetry
from .settings import APPLICATION_ID, TENANT_ID, Settings, model_api_key
from .stores import (
    InvestigationLog,
    PostgresBehaviorStateStore,
    PostgresCapabilityRegistry,
    PostgresFeedbackStore,
    PostgresProvenanceStore,
    PostgresRefreshStore,
    ReleaseRegister,
    open_pool,
    table_counts,
)

BEHAVIOR_RULES = (
    BehaviorRule(
        policy_id="stop-repeated-investigation",
        pattern_id="repeated_tool_call",
        threshold=3,
        intervention=InterventionType.STOP,
        message="The same evidence lookup repeated three times; stop and report.",
    ),
)


@dataclass
class Backends:
    """The persistence the investigator uses."""

    evidence: EvidenceStore
    feedback: FeedbackStore
    behavior: BehaviorStateStore
    mcp_registry: CapabilityRegistry
    refresh: StateStore
    provenance: ProvenanceStore
    policy: RuntimeStore
    investigations: InvestigationRecords
    release_register: Any
    counts: Callable[[], Mapping[str, int]]
    close: Callable[[], None]


@dataclass
class Runtime:
    """A running investigator and the components it owns."""

    settings: Settings
    telemetry: AppTelemetry
    backends: Backends
    mcp: MCPRuntime
    refresh: RefreshEngine
    policy: RuntimePolicy
    agent: Agent | None
    investigator: Investigator | None


class ModelEvidenceFilter(CapabilityFilter):
    """Offers the model local tools and the read-only workspace server.

    Browser and reference MCP surfaces stay with the application, which
    collects that evidence itself under the same policy.
    """

    def allows(self, task: str, capability: CapabilityDescriptor) -> bool:
        """Admit local tools and filesystem MCP tools."""
        del task
        if capability.kind is CapabilityKind.TOOL:
            return True
        return (
            capability.kind is CapabilityKind.MCP
            and capability.model_callable
            and capability.metadata.get("mcp_server_id") == FILESYSTEM
        )


def chat_model(settings: Settings) -> ChatOpenAI | None:
    """Return the OpenAI-compatible model, or `None` without an API key."""
    api_key = model_api_key()
    if api_key is None:
        return None
    return ChatOpenAI(
        model=settings.model,
        base_url=settings.model_base_url,
        api_key=api_key,
        timeout=120,
        max_retries=2,
        use_responses_api=False,
    )


def summarizer(
    model: BaseChatModel, analysis: AnalysisConfig | None = None
) -> IntelligentSummarizationMiddleware:
    """Summarize tool conversations above 16k tokens, keeping 12 messages."""
    counter = LangChainTokenCounter()
    return IntelligentSummarizationMiddleware(
        LangChainMiddlewareConfig(
            context=ContextSageConfig(
                model=LangChainSummaryModel(model),
                budget=BudgetConfig(
                    target=ModelBudget(128_000),
                    summary=ModelBudget(64_000),
                    target_counter=counter,
                    summary_counter=counter,
                ),
                reduction=ReductionConfig(
                    trigger=("tokens", 16_000), keep=("messages", 12)
                ),
                analysis=analysis or AnalysisConfig(),
            )
        )
    )


def build_agent(
    *,
    model: BaseChatModel,
    embeddings: Embeddings,
    backends: Backends,
    mcp: MCPRuntime,
    policy: RuntimePolicy,
    explainability: XAIRuntime,
    telemetry: AppTelemetry,
    context_analysis: AnalysisConfig | None = None,
) -> Agent:
    """Create the investigator's ReAct agent."""
    return create_agent(
        AgentConfig(
            model=model,
            tools=[evidence_search_tool(backends.evidence)],
            system_prompt=SYSTEM_PROMPT,
            middleware=[
                summarizer(model, context_analysis),
                BehaviorWeaveMiddleware(
                    BehaviorEngine(
                        policies=BEHAVIOR_RULES, state_store=backends.behavior
                    ),
                    on_decision=behavior_signals,
                ),
                ModelCallLimitMiddleware(run_limit=8),
            ],
            topology=TopologyConfig(pattern="react"),
            limits=ExecutionLimits(max_depth=0),
            capabilities=CapabilityConfig(
                objects={RELEASE_DECISION: backends.release_register},
                router=DefaultCapabilityRouter(
                    capability_filter=ModelEvidenceFilter(),
                    embeddings=embeddings,
                    retriever=EvidenceRetriever(index=backends.evidence),
                    reranker=EvidenceReranker(),
                    max_results=12,
                ),
                mcp=mcp,
            ),
            policy=policy_manager(backends.policy, policy),
            observability=ObservabilityConfig(
                explainability=explainability, observers=telemetry.observers
            ),
        )
    )


@asynccontextmanager
async def open_runtime(
    settings: Settings,
    backends: Backends,
    *,
    model: BaseChatModel | None,
    embeddings: Embeddings,
    mcp_targets: Mapping[str, Any],
    telemetry: AppTelemetry,
    context_analysis: AnalysisConfig | None = None,
) -> AsyncIterator[Runtime]:
    """Start the MCP servers, refresh the evidence index, and build the agent.

    The application can run without a model API key; investigations then
    report that the model is not configured. `context_analysis` configures how
    ContextSage parses the history it summarizes.
    """
    async with AsyncExitStack() as stack:
        agent: Agent | None = None

        def stop_telemetry() -> None:
            # The agent shuts the observers down itself once it exists.
            if agent is None:
                telemetry.shutdown()
            else:
                telemetry.close_providers()

        stack.callback(stop_telemetry)
        mcp = await stack.enter_async_context(
            MCPRuntime(
                RuntimeConfig(
                    registry=backends.mcp_registry,
                    max_concurrency=6,
                    resilience=ResiliencePolicy(operation_timeout=60.0),
                )
            )
        )
        for server_id, target in mcp_targets.items():
            await mcp.register(
                RegisterServerRequest(
                    server_id=server_id,
                    target=target,
                    refresh=RefreshPolicy(on_register=True),
                )
            )
        refresh = RefreshEngine(
            RefreshEngineConfig(
                source=WorkspaceSource(settings.workspace),
                operation=IndexOperation(backends.evidence),
                store=backends.refresh,
            )
        )
        stack.push_async_callback(refresh.close)
        await refresh.refresh(RefreshRequest())
        registry = Registry()
        registry.register(ProvenanceStore, backends.provenance)
        explainability = XAIRuntime(
            registry=registry,
            application_id=APPLICATION_ID,
            tenant_id=TENANT_ID,
            graph_id="engineering-investigation",
        )
        stack.push_async_callback(explainability.close)
        feedback = FeedbackManager(store=backends.feedback)
        stack.push_async_callback(feedback.aclose)
        policy = runtime_policy(
            target_site_url=settings.target_site_url,
            approval_ttl_seconds=settings.approval_ttl_seconds,
        )
        investigator: Investigator | None = None
        if model is not None:
            agent = build_agent(
                model=model,
                embeddings=embeddings,
                backends=backends,
                mcp=mcp,
                policy=policy,
                explainability=explainability,
                telemetry=telemetry,
                context_analysis=context_analysis,
            )
            stack.callback(agent.close)
            investigator = Investigator(
                agent=agent,
                model=model,
                evidence=backends.evidence,
                investigations=backends.investigations,
                feedback=feedback,
                policy_store=backends.policy,
                workspace=settings.workspace,
                target_site_url=settings.target_site_url,
                timeout=settings.investigation_timeout,
            )
        yield Runtime(
            settings=settings,
            telemetry=telemetry,
            backends=backends,
            mcp=mcp,
            refresh=refresh,
            policy=policy,
            agent=agent,
            investigator=investigator,
        )


def postgres_backends(settings: Settings, embeddings: Embeddings) -> Backends:
    """Open the PostgreSQL stores and create their tables."""
    pool = open_pool(settings.database_url)
    try:
        evidence = EvidenceIndex(pool, embeddings)
        feedback = PostgresFeedbackStore(pool)
        behavior = PostgresBehaviorStateStore(pool)
        registry = PostgresCapabilityRegistry(pool)
        refresh = PostgresRefreshStore(pool)
        provenance = PostgresProvenanceStore(pool)
        investigations = InvestigationLog(pool)
        register = ReleaseRegister(pool)
        for store in (
            evidence,
            feedback,
            behavior,
            registry,
            refresh,
            provenance,
            investigations,
            register,
        ):
            store.initialize()
        policy_store = PostgresRuntimeStore(
            settings.database_url,
            schema="agentbarrier",
            create_schema=True,
            migrate=True,
        )
    except BaseException:
        pool.close()
        raise

    def close() -> None:
        try:
            policy_store.close()
        finally:
            pool.close()

    return Backends(
        evidence=evidence,
        feedback=feedback,
        behavior=behavior,
        mcp_registry=registry,
        refresh=refresh,
        provenance=provenance,
        policy=policy_store,
        investigations=investigations,
        release_register=register,
        counts=lambda: table_counts(pool),
        close=close,
    )


@asynccontextmanager
async def production_runtime() -> AsyncIterator[Runtime]:
    """Run the investigator against PostgreSQL, Ollama, and the npm MCP servers."""
    settings = Settings.from_environment()
    telemetry = start_telemetry(settings)
    embeddings = OllamaEmbeddings(
        model=settings.embedding_model, base_url=settings.ollama_url
    )
    backends = await asyncio.to_thread(postgres_backends, settings, embeddings)
    try:
        async with open_runtime(
            settings,
            backends,
            model=chat_model(settings),
            embeddings=embeddings,
            mcp_targets=server_targets(settings),
            telemetry=telemetry,
        ) as runtime:
            yield runtime
    finally:
        backends.close()
