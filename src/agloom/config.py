"""The single configuration object accepted by `create_agent`.

`AgentConfig` groups the agent's configuration into validated, immutable
sections. Declarative settings (topologies, limits, loop bounds, breakpoints)
are validated strictly and serialize with `model_dump()`; runtime objects
(models, tools, checkpointers, observers, ecosystem runtimes) are owned by the
application, kept by identity, and excluded from serialization and ``repr``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Self

from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SkipValidation,
    field_validator,
    model_validator,
)

from agloom.capabilities.registry import CapabilityRegistry
from agloom.capabilities.router import CapabilityRouter
from agloom.compiler.compiler import ArchitectureCompiler
from agloom.loop.contracts import LoopController, LoopEvaluator, LoopObserver
from agloom.loop.models import LoopPolicy
from agloom.models import (
    ExecutionLimits,
    PipelineStage,
    Strategy,
    TopologyName,
    WorkerSpec,
    parse_composition,
    parse_pattern,
)
from agloom.observability.base import Observer
from agloom.observability.events import AgentEvent
from agloom.policy.manager import PolicyManager
from agloom.topology.supervisor import FINISH
from agloom.topology.swarm import STOP

if TYPE_CHECKING:
    from agxai import XAIRuntime
    from feedback_manager import FeedbackManager
    from mcp_capability_router import MCPRuntime
    from refresh_engine import RefreshEngine
else:
    # Ecosystem runtimes are imported on first use; their fields skip validation.
    XAIRuntime = FeedbackManager = MCPRuntime = RefreshEngine = Any

_RESERVED_WORKER_NAMES = frozenset({FINISH, STOP})


def _runtime(default: Any = None) -> Any:
    """A field holding an application-owned object, kept by identity."""
    return Field(default=default, exclude=True, repr=False)


class _Section(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)


class TopologyConfig(_Section):
    """How a request is executed: DIRECT or one of eight topologies.

    Attributes:
        pattern: One topology (explicit, no analysis), a list of topologies
            (an allow-list for automatic selection), or `None` for automatic
            selection between DIRECT and all eight topologies.
        composition: Two to four child topologies for Hybrid; required when
            `pattern` names Hybrid.
        workers: Workers for Supervisor, Swarm, and Blackboard.
        stages: Stages for Pipeline.
        max_reflections: Maximum Reflection review rounds (1 to 5).
        strategy: A custom execution strategy.
        compiler: A custom architecture compiler.
    """

    pattern: tuple[TopologyName, ...] | None = None
    composition: tuple[TopologyName, ...] = ()
    workers: tuple[WorkerSpec, ...] = ()
    stages: tuple[PipelineStage, ...] = ()
    max_reflections: int = Field(default=1, ge=1, le=5)
    strategy: SkipValidation[Strategy | None] = _runtime()
    compiler: SkipValidation[ArchitectureCompiler | None] = _runtime()

    @field_validator("pattern", mode="before")
    @classmethod
    def _parse_pattern(cls, value: Any) -> tuple[TopologyName, ...] | None:
        return parse_pattern(value)

    @field_validator("composition", mode="before")
    @classmethod
    def _parse_composition(cls, value: Any) -> tuple[TopologyName, ...]:
        if not value and not isinstance(value, str):
            return ()
        return parse_composition(value)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.pattern is not None:
            hybrid = TopologyName.HYBRID in self.pattern
            if hybrid and not self.composition:
                raise ValueError("the Hybrid topology requires an explicit composition")
            if self.composition and not hybrid:
                raise ValueError(
                    "composition is only valid when Hybrid can be selected"
                )
        _require_unique("worker", [worker.name for worker in self.workers])
        _require_unique("pipeline stage", [stage.name for stage in self.stages])
        reserved = sorted(
            {worker.name for worker in self.workers} & _RESERVED_WORKER_NAMES
        )
        if reserved:
            raise ValueError(f"reserved worker names cannot be used: {reserved}")
        return self

    @property
    def explicit(self) -> bool:
        """Whether exactly one topology is configured, so no analysis runs."""
        return self.pattern is not None and len(self.pattern) == 1


class CapabilityConfig(_Section):
    """Capabilities beyond the agent's tools.

    Attributes:
        objects: Application capability objects by name.
        registry: A custom capability catalog.
        router: A custom router; defaults to `DefaultCapabilityRouter()`.
        mcp: An `mcp_capability_router.MCPRuntime` owned by the application.
    """

    objects: SkipValidation[Mapping[str, Any]] = _runtime({})
    registry: SkipValidation[CapabilityRegistry | None] = _runtime()
    router: SkipValidation[CapabilityRouter | None] = _runtime()
    mcp: SkipValidation[MCPRuntime | None] = _runtime()


class CheckpointConfig(_Section):
    """Durable, resumable execution.

    Attributes:
        checkpointer: A LangGraph checkpointer for durable, resumable runs.
        authorizer: Authorizes the caller's `thread_id`; required with a
            checkpointer.
        interrupt_before: Topology node names to pause before; requires a
            checkpointer and one explicit pattern.
        interrupt_after: Topology node names to pause after; requires a
            checkpointer and one explicit pattern.
    """

    checkpointer: SkipValidation[BaseCheckpointSaver[Any] | None] = _runtime()
    authorizer: SkipValidation[Callable[[str], bool] | None] = _runtime()
    interrupt_before: tuple[str, ...] = ()
    interrupt_after: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.checkpointer is None and (
            self.interrupt_before or self.interrupt_after
        ):
            raise ValueError(
                "interrupt_before and interrupt_after require a checkpointer"
            )
        if self.checkpointer is not None and self.authorizer is None:
            raise ValueError(
                "a checkpointer requires an authorizer that validates thread IDs"
            )
        return self


class LoopConfig(_Section):
    """Loop Engineering: the objective-driven control loop around each agent run.

    Attributes:
        policy: Loop Engineering bounds; one-shot by default.
        observer: Custom loop observer.
        evaluator: Custom loop evaluator. Multi-iteration policies without a
            custom observer or evaluator use a `ModelLoopEvaluator`.
        controller: Custom loop controller.
    """

    policy: LoopPolicy = Field(default_factory=LoopPolicy)
    observer: SkipValidation[LoopObserver | None] = _runtime()
    evaluator: SkipValidation[LoopEvaluator | None] = _runtime()
    controller: SkipValidation[LoopController | None] = _runtime()


class ObservabilityConfig(_Section):
    """Runtime events and explainability.

    Attributes:
        observers: Observers or plain event callables, such as
            `Telemetry.observer()` or `LoggingObserver()`.
        explainability: An `agxai.XAIRuntime` instrumenting model and graph
            runs with evidence and provenance.
    """

    observers: SkipValidation[tuple[Observer | Callable[[AgentEvent], object], ...]] = (
        _runtime(())
    )
    explainability: SkipValidation[XAIRuntime | None] = _runtime()

    @field_validator("observers", mode="before")
    @classmethod
    def _to_tuple(cls, value: Any) -> tuple[Any, ...]:
        return tuple(value)


class AgentConfig(_Section):
    """The complete configuration of one agent.

    Attributes:
        model: The LangChain chat model. Automatic selection and the routing
            topologies require structured-output support.
        tools: LangChain tools or annotated functions.
        system_prompt: Trusted instructions for every model call that executes
            a request; task analysis and loop evaluation use their own
            instructions.
        middleware: LangChain agent middleware applied to every tool-capable
            agent, such as ContextSage or BehaviorWeave middleware.
        topology: DIRECT and topology selection, workers, and stages.
        limits: Recursion, parallelism, plan, handoff, and worker limits.
        capabilities: Application capabilities, routing, and MCP.
        policy: A [`PolicyManager`][agloom.PolicyManager] governing tool calls.
        checkpoint: Checkpointing, thread authorization, and breakpoints.
        loop: Loop Engineering policy and components.
        feedback: A `feedback_manager.FeedbackManager` whose human feedback on
            the thread applies to every later iteration.
        refresh: A `refresh_engine.RefreshEngine` used by the REFRESH action.
        observability: Observers and explainability.
    """

    model: BaseChatModel = Field(exclude=True, repr=False)
    tools: SkipValidation[tuple[BaseTool | Callable[..., Any], ...]] = _runtime(())
    system_prompt: str | None = None
    middleware: SkipValidation[tuple[AgentMiddleware[Any, Any], ...]] = _runtime(())
    topology: TopologyConfig = Field(default_factory=TopologyConfig)
    limits: ExecutionLimits = Field(default_factory=ExecutionLimits)
    capabilities: CapabilityConfig = Field(default_factory=CapabilityConfig)
    policy: SkipValidation[PolicyManager | None] = _runtime()
    checkpoint: CheckpointConfig = Field(default_factory=CheckpointConfig)
    loop: LoopConfig = Field(default_factory=LoopConfig)
    feedback: SkipValidation[FeedbackManager | None] = _runtime()
    refresh: SkipValidation[RefreshEngine | None] = _runtime()
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)

    @field_validator("tools", "middleware", mode="before")
    @classmethod
    def _to_tuple(cls, value: Any) -> tuple[Any, ...]:
        return tuple(value)

    @field_validator("system_prompt")
    @classmethod
    def _strip_prompt(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None

    @model_validator(mode="after")
    def _check(self) -> Self:
        checkpoint = self.checkpoint
        breakpoints = checkpoint.interrupt_before or checkpoint.interrupt_after
        if breakpoints and not self.topology.explicit:
            raise ValueError(
                "interrupt_before and interrupt_after name topology nodes and require "
                "one explicit pattern"
            )
        if self.loop.policy.allow_refresh and self.refresh is None:
            raise ValueError("LoopPolicy(allow_refresh=True) requires a refresh engine")
        if self.loop.policy.allow_topology_change and self.topology.explicit:
            raise ValueError(
                "LoopPolicy(allow_topology_change=True) requires automatic selection "
                "or an allow-list of topologies"
            )
        return self


def _require_unique(kind: str, names: list[str]) -> None:
    if len(set(names)) != len(names):
        raise ValueError(f"{kind} names must be unique")
