"""Agloom: intelligent execution for autonomous AI agents.

Build agents with [`create_agent`][agloom.create_agent] from one
[`AgentConfig`][agloom.AgentConfig].
"""

from importlib.metadata import version as _version
from typing import TYPE_CHECKING, Any

from agloom._asynchrony import async_only
from agloom.agent import Agent, create_agent
from agloom.agent.agent import BREAKPOINT_INTERRUPT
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
from agloom.compiler import ArchitectureCompiler
from agloom.config import (
    AgentConfig,
    CapabilityConfig,
    CheckpointConfig,
    LoopConfig,
    ObservabilityConfig,
    TopologyConfig,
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
from agloom.policy import APPROVAL_INTERRUPT, RECONCILIATION_INTERRUPT, PolicyManager
from agloom.strategy import StrategyEngine
from agloom.topology import Topology, TopologyArtifact, TopologyBuildContext

if TYPE_CHECKING:
    from agloom.integrations import (
        ResourceAdmissionMiddleware,
        RetrievalLoomCapabilityRouter,
        SandboxCommand,
        SkillsMiddleware,
        SufficiencyMiddleware,
        ToolOutputParsingMiddleware,
        behavior_middleware,
        context_middleware,
        sandbox_tool,
    )

__version__ = _version("agloom")

__all__ = [
    "APPROVAL_INTERRUPT",
    "BREAKPOINT_INTERRUPT",
    "HYBRID_MAX_TOPOLOGIES",
    "HYBRID_MIN_TOPOLOGIES",
    "LOOP_INTERRUPT",
    "RECONCILIATION_INTERRUPT",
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
    "CancellationError",
    "CapabilityConfig",
    "CapabilityDescriptor",
    "CapabilityError",
    "CapabilityFilter",
    "CapabilityKind",
    "CapabilityRegistry",
    "CapabilityResolutionError",
    "CapabilityRouter",
    "CapabilitySelection",
    "CheckpointConfig",
    "CompilationError",
    "ConfigurationError",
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
    "PolicyManager",
    "PolicyViolationError",
    "ProgressStatus",
    "RecursionLimitError",
    "ResourceAdmissionMiddleware",
    "RetrievalLoomCapabilityRouter",
    "SandboxCommand",
    "SkillsMiddleware",
    "Strategy",
    "StrategyEngine",
    "SufficiencyMiddleware",
    "SuggestedStage",
    "SuggestedWorker",
    "TaskAnalysis",
    "Telemetry",
    "TelemetryConfig",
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
    """Import ecosystem integrations on first use."""
    from importlib import import_module

    if name in {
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
