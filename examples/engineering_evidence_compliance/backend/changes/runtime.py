"""Composition of the change investigator: stores, MCP servers, policy, and agent.

`open_runtime` owns everything it starts and stops it in reverse order. The
application's runtime persists in PostgreSQL; tests compose the same runtime
with in-memory stores and in-process MCP servers.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from agentbarrier.runtime import RuntimePolicy, RuntimeStore
from agxai import ProvenanceStore, XAIConfig, XAIRuntime
from behaviorweave import BehaviorEngine, BehaviorStateStore, InterventionType
from behaviorweave import PolicyRule as BehaviorRule
from behaviorweave.integrations.langchain import BehaviorWeaveMiddleware
from contextsage import AnalysisConfig
from feedback_manager import FeedbackManager, FeedbackManagerConfig
from feedback_manager.contracts.store import FeedbackStore
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from mcp_capability_router import (
    CapabilityRegistry,
    MCPRuntime,
    RefreshPolicy,
    RegisterServerRequest,
    ResiliencePolicy,
    RuntimeConfig,
)
from psycopg_pool import ConnectionPool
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

from ..common import summarization
from ..observability import AppTelemetry
from ..settings import Settings
from ..stores import PostgresFeedbackStore, PostgresRefreshStore, table_counts
from . import APPLICATION_ID, TENANT_ID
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
from .mcp_servers import FILESYSTEM
from .stores import (
    TABLES,
    InvestigationLog,
    PostgresBehaviorStateStore,
    PostgresCapabilityRegistry,
    PostgresProvenanceStore,
    ReleaseRegister,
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


@dataclass
class Runtime:
    """A running change investigator and the components it owns."""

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
                summarization(
                    model,
                    trigger_tokens=16_000,
                    keep_messages=12,
                    analysis=context_analysis,
                ),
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
                source=WorkspaceSource(settings.changes_workspace),
                operation=IndexOperation(backends.evidence),
                store=backends.refresh,
            )
        )
        stack.push_async_callback(refresh.close)
        await refresh.refresh(RefreshRequest())
        explainability = XAIRuntime(
            XAIConfig(
                application_id=APPLICATION_ID,
                tenant_id=TENANT_ID,
                graph_id="engineering-investigation",
            )
        )
        stack.push_async_callback(explainability.close)
        explainability.register(backends.provenance)
        feedback = FeedbackManager(FeedbackManagerConfig(store=backends.feedback))
        stack.push_async_callback(feedback.aclose)
        policy = runtime_policy(
            target_site_url=settings.target_site_url,
            approval_ttl_seconds=settings.approval_ttl_seconds,
        )
        agent: Agent | None = None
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
            # The application shuts the shared observers down after both areas.
            stack.callback(agent.flush)
            investigator = Investigator(
                agent=agent,
                model=model,
                evidence=backends.evidence,
                investigations=backends.investigations,
                feedback=feedback,
                policy_store=backends.policy,
                workspace=settings.changes_workspace,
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


def postgres_backends(
    pool: ConnectionPool, policy_store: RuntimeStore, embeddings: Embeddings
) -> Backends:
    """Create the investigator's PostgreSQL tables on the application's pool."""
    evidence = EvidenceIndex(pool, embeddings)
    feedback = PostgresFeedbackStore(pool, TABLES["feedback"])
    behavior = PostgresBehaviorStateStore(pool)
    registry = PostgresCapabilityRegistry(pool)
    refresh = PostgresRefreshStore(pool, TABLES["refresh_states"])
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
        counts=lambda: table_counts(pool, TABLES),
    )
