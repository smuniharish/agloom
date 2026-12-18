"""Composition of the compliance auditor: stores, MCP servers, policy, and agent.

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
from behaviorweave import BehaviorEngine, InMemoryBehaviorStateStore, InterventionType
from behaviorweave import PolicyRule as BehaviorRule
from behaviorweave.integrations.langchain import BehaviorWeaveMiddleware
from contextsage import AnalysisConfig
from feedback_manager import FeedbackManager, FeedbackManagerConfig
from feedback_manager.contracts.store import FeedbackStore
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from mcp_capability_router import (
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
from .auditor import SYSTEM_PROMPT, Auditor, AuditRecords, UrlCheck
from .governance import RECORD_AUDIT, policy_manager, runtime_policy
from .policies import (
    IndexOperation,
    PolicyCatalog,
    PolicyFileSource,
    PolicyIndex,
    policy_search_tool,
)
from .stores import TABLES, AuditLog, ComplianceRegister

BEHAVIOR_RULES = (
    BehaviorRule(
        policy_id="stop-repeated-policy-search",
        pattern_id="repeated_tool_call",
        threshold=3,
        intervention=InterventionType.STOP,
        message="The same policy search repeated three times; stop and report.",
    ),
)


@dataclass
class Backends:
    """The persistence the auditor uses."""

    policies: PolicyCatalog
    feedback: FeedbackStore
    refresh: StateStore
    policy: RuntimeStore
    audits: AuditRecords
    register: Any
    counts: Callable[[], Mapping[str, int]]


@dataclass
class Runtime:
    """A running compliance auditor and the components it owns."""

    settings: Settings
    telemetry: AppTelemetry
    backends: Backends
    mcp: MCPRuntime
    refresh: RefreshEngine
    policy: RuntimePolicy
    agent: Agent | None
    auditor: Auditor | None


class LocalToolsOnly(CapabilityFilter):
    """Offers the model only the local policy search tool.

    Audited pages are untrusted, so browsing and the other MCP surfaces stay
    with the application, which collects that evidence under the same policy.
    """

    def allows(self, task: str, capability: CapabilityDescriptor) -> bool:
        """Admit local LangChain tools."""
        del task
        return capability.kind is CapabilityKind.TOOL


def build_agent(
    *,
    model: BaseChatModel,
    backends: Backends,
    mcp: MCPRuntime,
    policy: RuntimePolicy,
    telemetry: AppTelemetry,
    context_analysis: AnalysisConfig | None = None,
) -> Agent:
    """Create the auditor's ReAct agent."""
    return create_agent(
        AgentConfig(
            model=model,
            tools=[policy_search_tool(backends.policies)],
            system_prompt=SYSTEM_PROMPT,
            middleware=[
                summarization(
                    model,
                    trigger_tokens=100_000,
                    keep_messages=8,
                    analysis=context_analysis,
                ),
                BehaviorWeaveMiddleware(
                    BehaviorEngine(
                        policies=BEHAVIOR_RULES,
                        state_store=InMemoryBehaviorStateStore(),
                    ),
                    on_decision=behavior_signals,
                ),
            ],
            topology=TopologyConfig(pattern="react"),
            limits=ExecutionLimits(max_depth=0),
            capabilities=CapabilityConfig(
                objects={RECORD_AUDIT: backends.register},
                router=DefaultCapabilityRouter(capability_filter=LocalToolsOnly()),
                mcp=mcp,
            ),
            policy=policy_manager(backends.policy, policy),
            observability=ObservabilityConfig(observers=telemetry.observers),
        )
    )


@asynccontextmanager
async def open_runtime(
    settings: Settings,
    backends: Backends,
    *,
    model: BaseChatModel | None,
    mcp_targets: Mapping[str, Any],
    telemetry: AppTelemetry,
    check_url: UrlCheck,
    context_analysis: AnalysisConfig | None = None,
) -> AsyncIterator[Runtime]:
    """Start the MCP servers, refresh the policy index, and build the agent.

    The application can run without a model API key; audits then report that
    the model is not configured. `check_url` checks an audited URL and its
    redirects against the egress policy before the browser opens it.
    `context_analysis` overrides ContextSage's content analysis, for example
    to disable its code detector offline.
    """
    async with AsyncExitStack() as stack:
        mcp = await stack.enter_async_context(
            MCPRuntime(
                RuntimeConfig(
                    max_concurrency=3,
                    resilience=ResiliencePolicy(operation_timeout=30.0),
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
                source=PolicyFileSource(settings.policies_file),
                operation=IndexOperation(backends.policies),
                store=backends.refresh,
            )
        )
        stack.push_async_callback(refresh.close)
        await refresh.refresh(RefreshRequest())
        feedback = FeedbackManager(FeedbackManagerConfig(store=backends.feedback))
        stack.push_async_callback(feedback.aclose)
        policy = runtime_policy(approval_ttl_seconds=settings.approval_ttl_seconds)
        agent: Agent | None = None
        auditor: Auditor | None = None
        if model is not None:
            agent = build_agent(
                model=model,
                backends=backends,
                mcp=mcp,
                policy=policy,
                telemetry=telemetry,
                context_analysis=context_analysis,
            )
            # The application shuts the shared observers down after both areas.
            stack.callback(agent.flush)
            auditor = Auditor(
                agent=agent,
                model=model,
                policies=backends.policies,
                audits=backends.audits,
                feedback=feedback,
                policy_store=backends.policy,
                audit_counter=telemetry.audits,
                timeout=settings.audit_timeout,
                check_url=check_url,
            )
        yield Runtime(
            settings=settings,
            telemetry=telemetry,
            backends=backends,
            mcp=mcp,
            refresh=refresh,
            policy=policy,
            agent=agent,
            auditor=auditor,
        )


def postgres_backends(
    pool: ConnectionPool, policy_store: RuntimeStore, embeddings: Embeddings
) -> Backends:
    """Create the auditor's PostgreSQL tables on the application's pool."""
    policies = PolicyIndex(pool, embeddings)
    feedback = PostgresFeedbackStore(pool, TABLES["feedback"])
    refresh = PostgresRefreshStore(pool, TABLES["refresh_states"])
    audits = AuditLog(pool)
    register = ComplianceRegister(pool)
    for store in (policies, feedback, refresh, audits, register):
        store.initialize()
    return Backends(
        policies=policies,
        feedback=feedback,
        refresh=refresh,
        policy=policy_store,
        audits=audits,
        register=register,
        counts=lambda: table_counts(pool, TABLES),
    )
