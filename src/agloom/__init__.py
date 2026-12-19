"""Agloom: intelligent execution for autonomous AI agents.

Build agents with [`create_agent`][agloom.create_agent] from one
[`AgentConfig`][agloom.AgentConfig].
"""

from importlib.metadata import version as _version
from typing import TYPE_CHECKING, Any

from agloom._asynchrony import async_only
from agloom.capabilities import (
    AllowAllCapabilities,
    CapabilityDescriptor,
    CapabilityFilter,
    CapabilityKind,
    CapabilityRegistry,
    CapabilityRouter,
    CapabilitySelection,
    DefaultCapabilityRouter,
    InMemoryCapabilityRegistry,
)
from agloom.errors import (
    AgloomError,
    CancellationError,
    CapabilityError,
    CapabilityResolutionError,
    CompilationError,
    ConfigurationError,
    ExecutionError,
    ExecutionPaused,
    ExecutionTerminated,
    HarnessError,
    LoopBudgetExceededError,
    LoopDecisionError,
    LoopError,
    LoopEvaluationError,
    LoopStateError,
    PolicyConfigurationError,
    PolicyViolationError,
    RecursionLimitError,
    TopologyError,
    TopologySelectionError,
    WorkerTimeoutError,
)
from agloom.loop import (
    AsyncLoopEvaluator,
    DefaultLoopController,
    DefaultLoopEvaluator,
    DefaultLoopObserver,
    ExecutionStatus,
    IterationFailure,
    LoopAction,
    LoopAssessment,
    LoopBudget,
    LoopController,
    LoopDecision,
    LoopEvaluation,
    LoopEvaluator,
    LoopHistoryEntry,
    LoopObservation,
    LoopObserver,
    LoopPhase,
    LoopPolicy,
    LoopResult,
    LoopState,
    LoopTerminationReason,
    ModelLoopEvaluator,
    ObjectiveStatus,
    ProgressStatus,
    behavior_signals,
)
from agloom.loop.runner import LOOP_INTERRUPT
from agloom.models import (
    HYBRID_MAX_TOPOLOGIES,
    HYBRID_MIN_TOPOLOGIES,
    ArchitectureSpec,
    ExecutionBlueprint,
    ExecutionDecision,
    ExecutionLimits,
    ExecutionMode,
    PipelineStage,
    Strategy,
    SuggestedStage,
    SuggestedWorker,
    TaskAnalysis,
    TopologyName,
    WorkerSpec,
)
from agloom.observability import (
    AgentEvent,
    EventName,
    LangfuseObserver,
    LoggingObserver,
    Observer,
    OpenTelemetryObserver,
    Telemetry,
    TelemetryConfig,
)
from agloom.strategy import StrategyEngine

if TYPE_CHECKING:
    from agloom.a2a import (
        A2AAgentCardConfig,
        A2AExecutorConfig,
        A2AHandlerConfig,
        A2AInvocationRequest,
        A2ASendMessageToolConfig,
        A2AUser,
        AgloomAgentExecutor,
        a2a_send_message_tool,
        create_a2a_agent_card,
        create_a2a_handler,
        invoke_in_process,
    )
    from agloom.agent import Agent, create_agent
    from agloom.agent.agent import BREAKPOINT_INTERRUPT
    from agloom.agent.requests import (
        CapabilityExecutionRequest,
        CapabilityRouteRequest,
        LoopInvocationRequest,
        ResumeRequest,
    )
    from agloom.agent.structured import StructuredOutputConfig
    from agloom.compiler import ArchitectureCompiler
    from agloom.config import (
        AgentConfig,
        CapabilityConfig,
        CheckpointConfig,
        LoopConfig,
        ObservabilityConfig,
        TopologyConfig,
    )
    from agloom.integrations import (
        BehaviorMiddlewareConfig,
        ContextMiddlewareConfig,
        ResourceAdmissionConfig,
        ResourceAdmissionMiddleware,
        RetrievalLoomCapabilityRouter,
        RetrievalLoomRouterConfig,
        SandboxCommand,
        SandboxToolConfig,
        SkillsMiddleware,
        SkillsMiddlewareConfig,
        SufficiencyMiddleware,
        SufficiencyMiddlewareConfig,
        ToolOutputParsingConfig,
        ToolOutputParsingMiddleware,
        behavior_middleware,
        context_middleware,
        sandbox_tool,
    )
    from agloom.policy import (
        APPROVAL_INTERRUPT,
        RECONCILIATION_INTERRUPT,
        PolicyExecutionRequest,
        PolicyManager,
    )
    from agloom.topology import Topology, TopologyArtifact, TopologyBuildContext

__version__ = _version("agloom")

# LangChain loads NumPy with its agent middleware; keep it off the plain import path.
_RUNTIME_EXPORTS = {
    "APPROVAL_INTERRUPT": "agloom.policy",
    "BREAKPOINT_INTERRUPT": "agloom.agent.agent",
    "RECONCILIATION_INTERRUPT": "agloom.policy",
    "Agent": "agloom.agent",
    "AgentConfig": "agloom.config",
    "ArchitectureCompiler": "agloom.compiler",
    "CapabilityConfig": "agloom.config",
    "CapabilityExecutionRequest": "agloom.agent.requests",
    "CapabilityRouteRequest": "agloom.agent.requests",
    "CheckpointConfig": "agloom.config",
    "LoopConfig": "agloom.config",
    "LoopInvocationRequest": "agloom.agent.requests",
    "ObservabilityConfig": "agloom.config",
    "PolicyExecutionRequest": "agloom.policy",
    "PolicyManager": "agloom.policy",
    "ResumeRequest": "agloom.agent.requests",
    "StructuredOutputConfig": "agloom.agent.structured",
    "Topology": "agloom.topology",
    "TopologyArtifact": "agloom.topology",
    "TopologyBuildContext": "agloom.topology",
    "TopologyConfig": "agloom.config",
    "create_agent": "agloom.agent",
}

__all__ = [
    "APPROVAL_INTERRUPT",
    "BREAKPOINT_INTERRUPT",
    "HYBRID_MAX_TOPOLOGIES",
    "HYBRID_MIN_TOPOLOGIES",
    "LOOP_INTERRUPT",
    "RECONCILIATION_INTERRUPT",
    "A2AAgentCardConfig",
    "A2AExecutorConfig",
    "A2AHandlerConfig",
    "A2AInvocationRequest",
    "A2ASendMessageToolConfig",
    "A2AUser",
    "Agent",
    "AgentConfig",
    "AgentEvent",
    "AgloomAgentExecutor",
    "AgloomError",
    "AllowAllCapabilities",
    "ArchitectureCompiler",
    "ArchitectureSpec",
    "AsyncLoopEvaluator",
    "BehaviorMiddlewareConfig",
    "CancellationError",
    "CapabilityConfig",
    "CapabilityDescriptor",
    "CapabilityError",
    "CapabilityExecutionRequest",
    "CapabilityFilter",
    "CapabilityKind",
    "CapabilityRegistry",
    "CapabilityResolutionError",
    "CapabilityRouteRequest",
    "CapabilityRouter",
    "CapabilitySelection",
    "CheckpointConfig",
    "CompilationError",
    "ConfigurationError",
    "ContextMiddlewareConfig",
    "DefaultCapabilityRouter",
    "DefaultLoopController",
    "DefaultLoopEvaluator",
    "DefaultLoopObserver",
    "EventName",
    "ExecutionBlueprint",
    "ExecutionDecision",
    "ExecutionError",
    "ExecutionLimits",
    "ExecutionMode",
    "ExecutionPaused",
    "ExecutionStatus",
    "ExecutionTerminated",
    "HarnessError",
    "InMemoryCapabilityRegistry",
    "IterationFailure",
    "LangfuseObserver",
    "LoggingObserver",
    "LoopAction",
    "LoopAssessment",
    "LoopBudget",
    "LoopBudgetExceededError",
    "LoopConfig",
    "LoopController",
    "LoopDecision",
    "LoopDecisionError",
    "LoopError",
    "LoopEvaluation",
    "LoopEvaluationError",
    "LoopEvaluator",
    "LoopHistoryEntry",
    "LoopInvocationRequest",
    "LoopObservation",
    "LoopObserver",
    "LoopPhase",
    "LoopPolicy",
    "LoopResult",
    "LoopState",
    "LoopStateError",
    "LoopTerminationReason",
    "ModelLoopEvaluator",
    "ObjectiveStatus",
    "ObservabilityConfig",
    "Observer",
    "OpenTelemetryObserver",
    "PipelineStage",
    "PolicyConfigurationError",
    "PolicyExecutionRequest",
    "PolicyManager",
    "PolicyViolationError",
    "ProgressStatus",
    "RecursionLimitError",
    "ResourceAdmissionConfig",
    "ResourceAdmissionMiddleware",
    "ResumeRequest",
    "RetrievalLoomCapabilityRouter",
    "RetrievalLoomRouterConfig",
    "SandboxCommand",
    "SandboxToolConfig",
    "SkillsMiddleware",
    "SkillsMiddlewareConfig",
    "Strategy",
    "StrategyEngine",
    "StructuredOutputConfig",
    "SufficiencyMiddleware",
    "SufficiencyMiddlewareConfig",
    "SuggestedStage",
    "SuggestedWorker",
    "TaskAnalysis",
    "Telemetry",
    "TelemetryConfig",
    "ToolOutputParsingConfig",
    "ToolOutputParsingMiddleware",
    "Topology",
    "TopologyArtifact",
    "TopologyBuildContext",
    "TopologyConfig",
    "TopologyError",
    "TopologyName",
    "TopologySelectionError",
    "WorkerSpec",
    "WorkerTimeoutError",
    "__version__",
    "a2a_send_message_tool",
    "async_only",
    "behavior_middleware",
    "behavior_signals",
    "context_middleware",
    "create_a2a_agent_card",
    "create_a2a_handler",
    "create_agent",
    "invoke_in_process",
    "sandbox_tool",
]


def __getattr__(name: str) -> Any:
    """Import agent runtime and ecosystem integrations on first use."""
    from importlib import import_module

    if name in _RUNTIME_EXPORTS:
        value = getattr(import_module(_RUNTIME_EXPORTS[name]), name)
        globals()[name] = value
        return value

    if name in {
        "A2AAgentCardConfig",
        "A2AExecutorConfig",
        "A2AHandlerConfig",
        "A2AInvocationRequest",
        "A2ASendMessageToolConfig",
        "A2AUser",
        "AgloomAgentExecutor",
        "a2a_send_message_tool",
        "create_a2a_agent_card",
        "create_a2a_handler",
        "invoke_in_process",
    }:
        return getattr(import_module("agloom.a2a"), name)

    integrations = import_module("agloom.integrations")
    if name in integrations.MODULES:
        return getattr(integrations, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """Keep deferred runtime names discoverable before first access."""
    return sorted(globals().keys() | set(__all__))
