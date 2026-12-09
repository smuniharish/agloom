"""Per-invocation runtime context shared by Agloom graphs and middleware.

The loop-level context travels in the LangGraph run configuration under a
private key; each topology execution additionally runs inside a context
variable scope, which LangGraph propagates to its nodes, threads, and tasks.
The context is never persisted: checkpointers store only JSON-compatible
values.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Awaitable, Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    empty_checkpoint,
)
from langgraph.config import get_config, get_stream_writer

from agloom.errors import (
    CancellationError,
    LoopBudgetExceededError,
    WorkerTimeoutError,
)

if TYPE_CHECKING:
    from agloom.agent._recursion import RecursionSession

RUN_KEY = "__agloom_run__"
# `RunContext.scratch` key of the worker nodes paused in the current run.
PAUSED_WORKERS = "paused_workers"
# `RunContext.scratch` key of the final loop state and whether it has a result.
FINAL_OUTCOME = "final_outcome"
# `RunContext.scratch` key of the human feedback ids applied by the current run.
FEEDBACK_CLAIMED = "feedback_claimed"
# Checkpoint namespace and metadata key of the per-iteration tool-call ledger.
_USAGE_NS = "agloom_tool_usage"
_USAGE_KEY = "agloom_tool_calls"

Emit = Callable[[str, Mapping[str, Any]], None]


class ToolUsageLedger:
    """The durable count of tool calls completed by one loop iteration.

    The count is stored through the checkpointer's public API, as checkpoints
    in a namespace below the iteration's own, so an iteration resumed after a
    pause or a process restart continues from the tool calls that completed
    before it stopped. Checkpoint ids encode the count, so the latest
    checkpoint holds the highest count however concurrent writes are ordered.
    """

    def __init__(self, saver: BaseCheckpointSaver[Any], config: RunnableConfig) -> None:
        configurable = config.get("configurable") or {}
        parent = configurable.get("checkpoint_ns") or ""
        namespace = f"{parent}|{_USAGE_NS}" if parent else _USAGE_NS
        self._saver = saver
        self._config: RunnableConfig = {
            "configurable": {
                "thread_id": configurable["thread_id"],
                "checkpoint_ns": namespace,
            }
        }

    def load(self) -> int:
        """Return the recorded count."""
        return _recorded(self._saver.get_tuple(self._config))

    async def aload(self) -> int:
        """Return the recorded count."""
        return _recorded(await self._saver.aget_tuple(self._config))

    def record(self, count: int) -> None:
        """Record that `count` tool calls completed."""
        self._saver.put(self._config, *_usage_checkpoint(count))

    async def arecord(self, count: int) -> None:
        """Record that `count` tool calls completed."""
        await self._saver.aput(self._config, *_usage_checkpoint(count))


def _usage_checkpoint(
    count: int,
) -> tuple[Checkpoint, CheckpointMetadata, dict[str, Any]]:
    checkpoint = empty_checkpoint()
    checkpoint["id"] = f"{count:012d}"
    metadata = cast(
        CheckpointMetadata,
        {"source": "update", "step": count, "parents": {}, _USAGE_KEY: count},
    )
    return checkpoint, metadata, {}


def _recorded(saved: CheckpointTuple | None) -> int:
    if saved is None:
        return 0
    count = cast(Mapping[str, Any], saved.metadata).get(_USAGE_KEY)
    return count if isinstance(count, int) else 0


class ToolBudget:
    """A thread-safe tool-call budget shared by every tool call of one iteration.

    `used` starts at the calls an interrupted attempt of the iteration already
    completed. A call is admitted before it runs; it is released when a pause
    interrupts it, because the resumed run admits it again, and it is settled,
    and recorded in the ledger, when it finishes.
    """

    def __init__(
        self, limit: int, used: int = 0, ledger: ToolUsageLedger | None = None
    ) -> None:
        self.limit = limit
        self._used = used
        self._settled = used
        self._ledger = ledger
        self._lock = threading.Lock()

    @property
    def used(self) -> int:
        """The number of tool calls admitted so far."""
        with self._lock:
            return self._used

    @property
    def remaining(self) -> int:
        """The number of tool calls that can still be admitted."""
        with self._lock:
            return max(self.limit - self._used, 0)

    def consume(self) -> None:
        """Admit one tool call.

        Raises:
            LoopBudgetExceededError: If the budget is exhausted.
        """
        with self._lock:
            if self._used >= self.limit:
                raise LoopBudgetExceededError(
                    f"tool-call budget of {self.limit} exhausted before tool execution"
                )
            self._used += 1

    def record_executed(self, count: int) -> None:
        """Account for `count` calls that already ran outside Agloom's control.

        Raises:
            LoopBudgetExceededError: If the calls overran the budget.
        """
        if count <= 0:
            return
        total = self._account(count)
        if self._ledger is not None:
            self._ledger.record(total)
        self._require_within(count)

    async def arecord_executed(self, count: int) -> None:
        """Account for `count` calls that already ran outside Agloom's control.

        Raises:
            LoopBudgetExceededError: If the calls overran the budget.
        """
        if count <= 0:
            return
        total = self._account(count)
        if self._ledger is not None:
            await self._ledger.arecord(total)
        self._require_within(count)

    def _account(self, count: int) -> int:
        with self._lock:
            self._used += count
            self._settled += count
            return self._settled

    def _require_within(self, count: int) -> None:
        with self._lock:
            used = self._used
        if used > self.limit:
            raise LoopBudgetExceededError(
                f"the model provider executed {count} provider-native tool "
                f"call(s), overrunning the tool-call budget of {self.limit} "
                f"({used} used); provider-native calls are accounted after "
                "they run"
            )

    def release(self) -> None:
        """Return the admission of a call that a pause interrupted."""
        with self._lock:
            self._used -= 1

    def settle(self) -> None:
        """Record one finished tool call."""
        count = self._settle()
        if self._ledger is not None:
            self._ledger.record(count)

    async def asettle(self) -> None:
        """Record one finished tool call."""
        count = self._settle()
        if self._ledger is not None:
            await self._ledger.arecord(count)

    def _settle(self) -> int:
        with self._lock:
            self._settled += 1
            return self._settled


class ChildRunner(Protocol):
    """Runs one recursive child task through the owning agent."""

    def run(self, task: str, config: RunnableConfig) -> str:
        """Run the child task synchronously and return its text result."""
        ...

    def arun(self, task: str, config: RunnableConfig) -> Awaitable[str]:
        """Run the child task asynchronously and return its text result."""
        ...


@dataclass(frozen=True)
class RunContext:
    """Runtime services available to one harness execution."""

    agent_id: str
    run_id: str
    cancel_event: threading.Event
    emit: Emit
    tool_names: frozenset[str] = frozenset()
    dynamic_tools: Mapping[str, BaseTool] = field(default_factory=dict)
    tools_offered: bool = True
    tool_budget: ToolBudget | None = None
    pausable: bool = False
    depth: int = 0
    recursion: RecursionSession | None = None
    child: ChildRunner | None = None
    worker_timeout: float | None = None
    resumed_nodes: frozenset[str] = frozenset()
    deadline: float | None = None
    errors: dict[int, BaseException] = field(default_factory=dict, compare=False)
    scratch: dict[str, Any] = field(default_factory=dict, compare=False)

    def check_cancelled(self) -> None:
        """Raise when the run was cancelled or the current worker's deadline passed."""
        if self.cancel_event.is_set():
            raise CancellationError("execution was cooperatively cancelled")
        if self.expired():
            raise WorkerTimeoutError(
                f"worker exceeded its {self.worker_timeout}s timeout"
            )

    def expired(self) -> bool:
        """Whether the current worker's deadline has passed."""
        return self.deadline is not None and time.monotonic() >= self.deadline

    def derive(self, **changes: Any) -> RunContext:
        """Return a copy with selected fields replaced."""
        return replace(self, **changes)

    def without_tools(self) -> RunContext:
        """Return a copy that offers the model no tools at all."""
        return replace(
            self, tool_names=frozenset(), dynamic_tools={}, tools_offered=False
        )


_SCOPE: ContextVar[RunContext | None] = ContextVar("agloom_scope", default=None)


def current_run(config: RunnableConfig | None = None) -> RunContext | None:
    """Return the run context of the current topology execution, if any.

    The scope set with `scoped` takes precedence over the run configuration,
    so the context survives runnable wrappers that rebuild configurations.
    """
    scope = _SCOPE.get()
    if scope is not None:
        return scope
    return configured_run(config)


def configured_run(config: RunnableConfig | None = None) -> RunContext | None:
    """Return the run context carried by a run configuration, if any."""
    if config is None:
        try:
            config = get_config()
        except RuntimeError:
            return None
    configurable = config.get("configurable") or {}
    run = configurable.get(RUN_KEY)
    return run if isinstance(run, RunContext) else None


@contextmanager
def scoped(run: RunContext | None) -> Generator[None]:
    """Make `run` the current run for the code executed inside the block."""
    token = _SCOPE.set(run)
    try:
        yield
    finally:
        _SCOPE.reset(token)


@contextmanager
def tools_withheld() -> Generator[None]:
    """Offer no tools to the model inside the block, provider-native tools included."""
    run = current_run()
    with scoped(run.without_tools() if run is not None else None):
        yield


def with_run(config: RunnableConfig | None, run: RunContext) -> RunnableConfig:
    """Return a copy of `config` that carries `run`."""
    resolved: dict[str, Any] = dict(config or {})
    configurable = dict(resolved.get("configurable") or {})
    configurable[RUN_KEY] = run
    resolved["configurable"] = configurable
    return cast(RunnableConfig, resolved)


def write_stream(payload: Mapping[str, Any]) -> None:
    """Write to the LangGraph `custom` stream when called inside a graph run.

    Outside a LangGraph run, including inside plain LangChain runnables, the
    payload is dropped.
    """
    try:
        writer = get_stream_writer()
    except (RuntimeError, KeyError):
        return
    writer(dict(payload))
