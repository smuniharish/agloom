"""OpenTelemetry traces and metrics for normalized Agloom runtime events.

OpenTelemetry is Agloom's only instrumentation layer: Prometheus, Grafana,
Langfuse, and OTLP backends receive Agloom telemetry through OpenTelemetry
exporters or a Collector. The observer uses the OpenTelemetry API only and never
installs, replaces, flushes, or shuts down a provider; `Telemetry` builds
application-owned SDK providers when the host has none.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

from opentelemetry import metrics, trace
from opentelemetry.metrics import Meter, MeterProvider
from opentelemetry.trace import Span, Status, StatusCode, Tracer, TracerProvider

from agloom.loop.models import LoopAction, LoopTerminationReason, ProgressStatus
from agloom.observability.base import Observer
from agloom.observability.events import AgentEvent, EventName

_INSTRUMENTATION = "agloom.observability"
_ERROR_EVENTS = frozenset(
    {EventName.EXECUTION_FAILED, EventName.ACTION_FAILED, EventName.WORKER_FAILED}
)
_TERMINAL_STATUS: dict[str, str] = {
    EventName.EXECUTION_COMPLETED: "completed",
    EventName.EXECUTION_FAILED: "failed",
    EventName.EXECUTION_CANCELLED: "cancelled",
    EventName.EXECUTION_PAUSED: "paused",
    EventName.EXECUTION_TERMINATED: "terminated",
}
# `ExecutionTerminated` carries `partial` or `terminated` in its payload.
_STOPPED_STATUSES = frozenset({"partial", "terminated"})
_POLICY_OUTCOMES: dict[str, str] = {
    EventName.TOOL_CALL_DENIED: "denied",
    EventName.APPROVAL_REQUIRED: "approval_required",
    EventName.ACTION_EXECUTED: "executed",
    EventName.ACTION_REPLAYED: "replayed",
    EventName.ACTION_FAILED: "failed",
}
_WORKER_OUTCOMES: dict[str, str] = {
    EventName.WORKER_COMPLETED: "completed",
    EventName.WORKER_FAILED: "failed",
    EventName.WORKER_CANCELLED: "cancelled",
    EventName.WORKER_TIMED_OUT: "timed_out",
}
_LOOP_FINISHED = frozenset({EventName.LOOP_COMPLETED, EventName.LOOP_TERMINATED})
_PROGRESS = frozenset(ProgressStatus)
_ACTIONS = frozenset(LoopAction)
_TERMINATIONS = frozenset(LoopTerminationReason)
_MAX_ATTRIBUTE_LENGTH = 256
_MAX_TRACKED_RUNS = 10_000
# Agent runs and workers take seconds to minutes; the SDK default buckets
# (0 to 10 000) are sized for milliseconds.
_DURATION_BUCKETS = (0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600, 1800)
_PENDING = "pending"
_UNKNOWN = "unknown"
# Execution spans in progress, shared by every observer in the process so an
# agent run started inside another agent's run (for example from a tool)
# nests under the enclosing execution span.
_EXECUTIONS: dict[str, Span] = {}
_EXECUTIONS_LOCK = threading.Lock()


@dataclass(slots=True)
class _Run:
    span: Span
    started_at: float
    topology: str


class OpenTelemetryObserver(Observer):
    """Emit OpenTelemetry spans and metrics for Agloom runtime events.

    Each execution gets one ``agloom.execution`` span, started at
    ``ExecutionStarted`` and ended at its completed, failed, cancelled, or
    paused event. An execution started inside another Agloom execution, such
    as an agent invoked from a tool, nests under the enclosing execution span
    and records it as ``agloom.parent_run.id``. Every event becomes a short
    ``agloom.event`` child span of
    its execution span; events outside a tracked execution are parented to the
    current OpenTelemetry context, so they nest under host spans such as the
    A2A SDK's server span.

    Only the event name, agent and run identifiers, and topology are exported
    on spans. Event payloads are deliberately excluded because they may contain
    application-specific or sensitive data.

    Metrics use bounded attributes only (no agent, run, or tool identifiers):

    - ``agloom.events{agloom.event.name,agloom.topology}``
    - ``agloom.executions{agloom.execution.status,agloom.topology}`` and the
      ``agloom.execution.duration`` histogram in seconds
    - ``agloom.executions.active``
    - ``agloom.policy.actions{agloom.policy.outcome}``
    - ``agloom.loop.iterations{agloom.loop.progress,agloom.topology}``,
      ``agloom.loop.decisions{agloom.loop.action}``, and
      ``agloom.loop.terminations{agloom.loop.termination_reason}``; values
      outside the Loop Engineering enums are recorded as ``unknown``
    - ``agloom.workers{agloom.worker.status,agloom.topology}`` and the
      ``agloom.worker.duration`` histogram in seconds; worker names are
      excluded because analysis can generate them

    Args:
        tracer: An existing tracer to emit spans through.
        tracer_provider: A host-owned tracer source.
        meter: An existing meter to record metrics through.
        meter_provider: A host-owned meter source.

    If neither tracer nor provider is supplied, the API's current global
    provider is used without changing global state; the same applies to
    metrics. With the API's default no-op providers, calls emit nothing.

    Raises:
        ValueError: If both a tracer and tracer provider, or both a meter and
            meter provider, are supplied.
    """

    def __init__(
        self,
        *,
        tracer: Tracer | None = None,
        tracer_provider: TracerProvider | None = None,
        meter: Meter | None = None,
        meter_provider: MeterProvider | None = None,
    ) -> None:
        if tracer is not None and tracer_provider is not None:
            raise ValueError("tracer and tracer_provider cannot both be supplied")
        if meter is not None and meter_provider is not None:
            raise ValueError("meter and meter_provider cannot both be supplied")
        self._tracer = (
            tracer
            if tracer is not None
            else trace.get_tracer(_INSTRUMENTATION, tracer_provider=tracer_provider)
        )
        meter = (
            meter
            if meter is not None
            else metrics.get_meter(_INSTRUMENTATION, meter_provider=meter_provider)
        )
        self._events = meter.create_counter(
            "agloom.events", unit="{event}", description="Runtime events."
        )
        self._executions = meter.create_counter(
            "agloom.executions",
            unit="{execution}",
            description="Finished executions.",
        )
        self._duration = meter.create_histogram(
            "agloom.execution.duration",
            unit="s",
            description="Execution duration.",
            explicit_bucket_boundaries_advisory=_DURATION_BUCKETS,
        )
        self._active = meter.create_up_down_counter(
            "agloom.executions.active",
            unit="{execution}",
            description="Executions in progress.",
        )
        self._policy_actions = meter.create_counter(
            "agloom.policy.actions",
            unit="{action}",
            description="Policy-governed tool call outcomes.",
        )
        self._loop_iterations = meter.create_counter(
            "agloom.loop.iterations",
            unit="{iteration}",
            description="Completed Loop Engineering iterations.",
        )
        self._loop_decisions = meter.create_counter(
            "agloom.loop.decisions",
            unit="{decision}",
            description="Loop Engineering decisions.",
        )
        self._loop_terminations = meter.create_counter(
            "agloom.loop.terminations",
            unit="{loop}",
            description="Finished Loop Engineering loops.",
        )
        self._workers = meter.create_counter(
            "agloom.workers",
            unit="{worker}",
            description="Finished worker executions.",
        )
        self._worker_duration = meter.create_histogram(
            "agloom.worker.duration",
            unit="s",
            description="Worker execution duration.",
            explicit_bucket_boundaries_advisory=_DURATION_BUCKETS,
        )
        self._runs: OrderedDict[str, _Run] = OrderedDict()
        self._lock = threading.Lock()

    def on_event(self, event: AgentEvent) -> None:
        """Record one event as spans and metrics without exporting its payload."""
        topology = _bounded(event.topology) if event.topology else _PENDING
        self._events.add(
            1, {"agloom.event.name": _bounded(event.name), "agloom.topology": topology}
        )
        if (outcome := _POLICY_OUTCOMES.get(event.name)) is not None:
            self._policy_actions.add(1, {"agloom.policy.outcome": outcome})
        if event.name == EventName.LOOP_ITERATION_COMPLETED:
            progress = _allowed(event.payload.get("progress_status"), _PROGRESS)
            self._loop_iterations.add(
                1, {"agloom.loop.progress": progress, "agloom.topology": topology}
            )
            action = _allowed(event.payload.get("action"), _ACTIONS)
            self._loop_decisions.add(1, {"agloom.loop.action": action})
        if event.name in _LOOP_FINISHED:
            reason = _allowed(event.payload.get("termination_reason"), _TERMINATIONS)
            self._loop_terminations.add(1, {"agloom.loop.termination_reason": reason})
        if (status := _WORKER_OUTCOMES.get(event.name)) is not None:
            labels = {"agloom.worker.status": status, "agloom.topology": topology}
            self._workers.add(1, labels)
            duration = event.payload.get("duration_seconds")
            if isinstance(duration, int | float):
                self._worker_duration.record(float(duration), labels)

        attributes = _span_attributes(event)
        timestamp = _nanoseconds(event)
        with self._lock:
            run = self._start_or_update_run(event, topology, attributes, timestamp)
        context = trace.set_span_in_context(run.span) if run is not None else None
        with self._tracer.start_as_current_span(
            "agloom.event",
            context=context,
            attributes=attributes,
            start_time=timestamp,
        ) as span:
            if event.name in _ERROR_EVENTS:
                span.set_status(Status(StatusCode.ERROR))
        self._finish_run(event, topology, timestamp)

    def _start_or_update_run(
        self,
        event: AgentEvent,
        topology: str,
        attributes: dict[str, str],
        timestamp: int,
    ) -> _Run | None:
        if event.name == EventName.EXECUTION_STARTED:
            previous = self._runs.pop(event.run_id, None)
            if previous is not None:
                _forget(event.run_id, previous.span)
                previous.span.end()
                self._active.add(-1)
            execution_attributes = {
                key: value
                for key, value in attributes.items()
                if key != "agloom.event.name"
            }
            parent = _execution_span(event.payload.get("parent_run_id"))
            if parent is not None:
                execution_attributes["agloom.parent_run.id"] = _bounded(
                    str(event.payload["parent_run_id"])
                )
            span = self._tracer.start_span(
                "agloom.execution",
                context=trace.set_span_in_context(parent)
                if parent is not None
                else None,
                attributes=execution_attributes,
                start_time=timestamp,
            )
            run = _Run(span=span, started_at=time.monotonic(), topology=topology)
            self._runs[event.run_id] = run
            _remember(event.run_id, span)
            self._active.add(1)
            if len(self._runs) > _MAX_TRACKED_RUNS:
                evicted_id, evicted = self._runs.popitem(last=False)
                _forget(evicted_id, evicted.span)
                evicted.span.end()
                self._active.add(-1)
            return run
        run = self._runs.get(event.run_id)
        if run is None:
            return None
        if event.name == EventName.DIRECT_EXECUTION_STARTED:
            run.topology = "direct"
        elif event.topology:
            run.topology = topology
        if run.span.is_recording():
            run.span.set_attribute("agloom.topology", run.topology)
        return run

    def _finish_run(self, event: AgentEvent, topology: str, timestamp: int) -> None:
        status = _TERMINAL_STATUS.get(event.name)
        if status is None:
            return
        if event.payload.get("status") in _STOPPED_STATUSES:
            status = str(event.payload["status"])
        with self._lock:
            run = self._runs.pop(event.run_id, None)
        if run is None:
            return
        _forget(event.run_id, run.span)
        resolved = topology if topology != _PENDING else run.topology
        if event.name == EventName.EXECUTION_FAILED:
            run.span.set_status(Status(StatusCode.ERROR))
        run.span.end(end_time=timestamp)
        labels = {"agloom.execution.status": status, "agloom.topology": resolved}
        self._active.add(-1)
        self._executions.add(1, labels)
        self._duration.record(time.monotonic() - run.started_at, labels)

    def shutdown(self) -> None:
        """End execution spans still open; host providers are left untouched."""
        with self._lock:
            runs = list(self._runs.items())
            self._runs.clear()
        for run_id, run in runs:
            _forget(run_id, run.span)
            run.span.end()
            self._active.add(-1)


def _remember(run_id: str, span: Span) -> None:
    with _EXECUTIONS_LOCK:
        _EXECUTIONS[run_id] = span


def _forget(run_id: str, span: Span) -> None:
    with _EXECUTIONS_LOCK:
        if _EXECUTIONS.get(run_id) is span:
            del _EXECUTIONS[run_id]


def _execution_span(run_id: object) -> Span | None:
    if not isinstance(run_id, str):
        return None
    with _EXECUTIONS_LOCK:
        return _EXECUTIONS.get(run_id)


def _span_attributes(event: AgentEvent) -> dict[str, str]:
    attributes = {
        "agloom.event.name": _bounded(event.name),
        "agloom.agent.id": _bounded(event.agent_id),
        "agloom.run.id": _bounded(event.run_id),
    }
    if event.topology is not None:
        attributes["agloom.topology"] = _bounded(event.topology)
    return attributes


def _nanoseconds(event: AgentEvent) -> int:
    return int(event.timestamp.timestamp() * 1_000_000_000)


def _bounded(value: str) -> str:
    return value[:_MAX_ATTRIBUTE_LENGTH]


def _allowed(value: object, allowed: frozenset[str]) -> str:
    return value if isinstance(value, str) and value in allowed else _UNKNOWN
