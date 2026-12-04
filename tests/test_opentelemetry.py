"""Tests for the optional OpenTelemetry event bridge."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode

from agloom.observability.events import AgentEvent, EventName
from agloom.observability.opentelemetry import OpenTelemetryObserver


def make_provider() -> tuple[TracerProvider, InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


def test_records_only_safe_event_fields_and_preserves_timestamp() -> None:
    provider, exporter = make_provider()
    timestamp = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    observer = OpenTelemetryObserver(tracer_provider=provider)

    observer.on_event(
        AgentEvent(
            name=EventName.EXECUTION_STARTED,
            agent_id="agent-1",
            run_id="run-1",
            timestamp=timestamp,
            topology="react",
            payload={
                "prompt": "private prompt",
                "tool_args": {"token": "private credential"},
            },
        )
    )

    (span,) = exporter.get_finished_spans()
    assert span.name == "agloom.event"
    assert span.start_time == int(timestamp.timestamp() * 1_000_000_000)
    assert span.attributes == {
        "agloom.event.name": EventName.EXECUTION_STARTED,
        "agloom.agent.id": "agent-1",
        "agloom.run.id": "run-1",
        "agloom.topology": "react",
    }
    assert "private" not in repr(span)


def test_failure_events_mark_spans_error_without_recording_error_details() -> None:
    provider, exporter = make_provider()
    observer = OpenTelemetryObserver(tracer_provider=provider)
    observer.on_event(
        AgentEvent(
            name=EventName.EXECUTION_FAILED,
            agent_id="agent",
            run_id="run",
            payload={"error": "secret-bearing exception"},
        )
    )

    (span,) = exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.status.description is None
    assert span.attributes == {
        "agloom.event.name": EventName.EXECUTION_FAILED,
        "agloom.agent.id": "agent",
        "agloom.run.id": "run",
    }
    assert "secret-bearing" not in repr(span)


def test_can_use_an_injected_tracer() -> None:
    provider, exporter = make_provider()
    observer = OpenTelemetryObserver(tracer=provider.get_tracer("host"))
    observer.on_event(
        AgentEvent(name=EventName.AGENT_CREATED, agent_id="agent", run_id="run")
    )
    assert len(exporter.get_finished_spans()) == 1


def test_default_noop_tracer_is_safe() -> None:
    observer = OpenTelemetryObserver(
        tracer=trace.NoOpTracerProvider().get_tracer("test")
    )
    observer.on_event(
        AgentEvent(name=EventName.AGENT_CREATED, agent_id="agent", run_id="run")
    )
    observer.flush()
    observer.shutdown()


def test_shutdown_does_not_shut_down_host_provider() -> None:
    provider, exporter = make_provider()
    observer = OpenTelemetryObserver(tracer_provider=provider)
    event = AgentEvent(name=EventName.AGENT_CREATED, agent_id="agent", run_id="run")
    observer.shutdown()
    observer.on_event(event)

    provider.get_tracer("host").start_span("host.after_observer_shutdown").end()
    assert {span.name for span in exporter.get_finished_spans()} == {
        "agloom.event",
        "host.after_observer_shutdown",
    }


def test_rejects_both_tracer_and_provider() -> None:
    provider, _ = make_provider()
    with pytest.raises(ValueError, match="cannot both"):
        OpenTelemetryObserver(
            tracer=provider.get_tracer("host"), tracer_provider=provider
        )


def test_attribute_values_are_bounded() -> None:
    provider, exporter = make_provider()
    observer = OpenTelemetryObserver(tracer_provider=provider)
    observer.on_event(
        AgentEvent(
            name="n" * 300,
            agent_id="a" * 300,
            run_id="r" * 300,
            topology="t" * 300,
        )
    )
    span = exporter.get_finished_spans()[0]
    assert all(
        isinstance(value, str) and len(value) == 256
        for value in (span.attributes or {}).values()
    )


def test_default_observer_does_not_replace_global_provider() -> None:
    provider = trace.get_tracer_provider()
    observer = OpenTelemetryObserver()
    assert trace.get_tracer_provider() is provider
    observer.shutdown()
    assert trace.get_tracer_provider() is provider


def _metrics(reader: InMemoryMetricReader) -> dict[str, list[tuple[dict, float]]]:
    data = reader.get_metrics_data()
    result: dict[str, list[tuple[dict, float]]] = {}
    assert data is not None
    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                result[metric.name] = [
                    (
                        dict(point.attributes or {}),
                        point.value if hasattr(point, "value") else point.count,
                    )
                    for point in metric.data.data_points
                ]
    return result


def _observer() -> tuple[
    OpenTelemetryObserver, InMemorySpanExporter, InMemoryMetricReader
]:
    provider, exporter = make_provider()
    reader = InMemoryMetricReader()
    observer = OpenTelemetryObserver(
        tracer_provider=provider,
        meter_provider=MeterProvider(metric_readers=[reader]),
    )
    return observer, exporter, reader


def _event(name: str, run_id: str = "run", topology: str | None = None) -> AgentEvent:
    return AgentEvent(name=name, agent_id="agent", run_id=run_id, topology=topology)


def test_execution_span_parents_events_and_records_bounded_metrics() -> None:
    observer, exporter, reader = _observer()

    observer.on_event(_event(EventName.EXECUTION_STARTED))
    observer.on_event(_event(EventName.TOPOLOGY_SELECTED, topology="planner"))
    observer.on_event(_event(EventName.TOOL_CALL_DENIED))
    observer.on_event(_event(EventName.LOOP_ITERATION_COMPLETED, topology="planner"))
    observer.on_event(_event(EventName.EXECUTION_COMPLETED))

    spans = exporter.get_finished_spans()
    (execution,) = [span for span in spans if span.name == "agloom.execution"]
    events = [span for span in spans if span.name == "agloom.event"]
    assert len(events) == 5
    assert execution.context is not None
    assert all(
        span.parent is not None and span.parent.span_id == execution.context.span_id
        for span in events
    )
    assert execution.attributes is not None
    assert execution.attributes["agloom.topology"] == "planner"

    metrics = _metrics(reader)
    assert metrics["agloom.executions"] == [
        ({"agloom.execution.status": "completed", "agloom.topology": "planner"}, 1)
    ]
    assert metrics["agloom.execution.duration"][0][1] == 1
    assert metrics["agloom.executions.active"] == [({}, 0)]
    assert metrics["agloom.policy.actions"] == [
        ({"agloom.policy.outcome": "denied"}, 1)
    ]
    assert metrics["agloom.loop.iterations"] == [({"agloom.topology": "planner"}, 1)]
    labels = [
        key for points in metrics.values() for attrs, _ in points for key in attrs
    ]
    assert "agloom.run.id" not in labels
    assert "agloom.agent.id" not in labels


def test_worker_outcomes_record_bounded_metrics_and_error_spans() -> None:
    observer, exporter, reader = _observer()

    def worker(name: str, **payload: object) -> AgentEvent:
        return AgentEvent(
            name=name,
            agent_id="agent",
            run_id="run",
            topology="supervisor",
            payload={"worker": "generated-name-123", **payload},
        )

    observer.on_event(worker(EventName.WORKER_STARTED))
    observer.on_event(worker(EventName.WORKER_COMPLETED, duration_seconds=0.5))
    observer.on_event(worker(EventName.WORKER_FAILED, duration_seconds=0.25))
    observer.on_event(worker(EventName.WORKER_CANCELLED))

    metrics = _metrics(reader)
    assert sorted(
        (attrs["agloom.worker.status"], value)
        for attrs, value in metrics["agloom.workers"]
    ) == [("cancelled", 1), ("completed", 1), ("failed", 1)]
    assert sorted(value for _, value in metrics["agloom.worker.duration"]) == [1, 1]
    assert all(
        set(attrs) == {"agloom.worker.status", "agloom.topology"}
        for attrs, _ in metrics["agloom.workers"]
    )
    failed = [
        span
        for span in exporter.get_finished_spans()
        if span.status.status_code == StatusCode.ERROR
    ]
    assert len(failed) == 1
    assert failed[0].attributes is not None
    assert "generated-name-123" not in str(dict(failed[0].attributes))


def test_failed_and_direct_executions_set_status_and_topology() -> None:
    observer, exporter, reader = _observer()

    observer.on_event(_event(EventName.EXECUTION_STARTED, run_id="direct"))
    observer.on_event(_event(EventName.DIRECT_EXECUTION_STARTED, run_id="direct"))
    observer.on_event(_event(EventName.EXECUTION_FAILED, run_id="direct"))

    (execution,) = [
        span
        for span in exporter.get_finished_spans()
        if span.name == "agloom.execution"
    ]
    assert execution.status.status_code == StatusCode.ERROR
    assert execution.attributes is not None
    assert execution.attributes["agloom.topology"] == "direct"
    assert _metrics(reader)["agloom.executions"] == [
        ({"agloom.execution.status": "failed", "agloom.topology": "direct"}, 1)
    ]


def test_events_outside_an_execution_nest_under_the_current_host_span() -> None:
    observer, exporter, _ = _observer()
    provider, host_exporter = make_provider()

    with provider.get_tracer("host").start_as_current_span("a2a.server") as host:
        observer.on_event(_event(EventName.EXECUTION_STARTED))
        observer.on_event(_event(EventName.EXECUTION_COMPLETED))
    host_trace = host.get_span_context().trace_id

    spans = exporter.get_finished_spans()
    assert {span.context.trace_id for span in spans if span.context} == {host_trace}
    (execution,) = [span for span in spans if span.name == "agloom.execution"]
    assert execution.parent is not None
    assert execution.parent.span_id == host.get_span_context().span_id
    assert host_exporter.get_finished_spans()[0].name == "a2a.server"


def test_restarted_evicted_and_shutdown_runs_end_their_spans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agloom.observability import opentelemetry as otel_module

    monkeypatch.setattr(otel_module, "_MAX_TRACKED_RUNS", 1)
    observer, exporter, reader = _observer()

    observer.on_event(_event(EventName.EXECUTION_STARTED, run_id="a"))
    observer.on_event(_event(EventName.EXECUTION_STARTED, run_id="a"))
    observer.on_event(_event(EventName.EXECUTION_STARTED, run_id="b"))
    observer.on_event(_event(EventName.EXECUTION_STARTED, run_id="c"))
    observer.on_event(_event(EventName.EXECUTION_COMPLETED, run_id="a"))
    observer.shutdown()

    executions = [
        span
        for span in exporter.get_finished_spans()
        if span.name == "agloom.execution"
    ]
    assert len(executions) == 4
    assert _metrics(reader)["agloom.executions.active"] == [({}, 0)]
    assert "agloom.executions" not in _metrics(reader)


def test_non_recording_tracers_still_track_executions() -> None:
    reader = InMemoryMetricReader()
    observer = OpenTelemetryObserver(
        tracer=trace.NoOpTracerProvider().get_tracer("test"),
        meter_provider=MeterProvider(metric_readers=[reader]),
    )

    observer.on_event(_event(EventName.EXECUTION_STARTED))
    observer.on_event(_event(EventName.TOPOLOGY_SELECTED, topology="react"))
    observer.on_event(_event(EventName.EXECUTION_COMPLETED))

    assert _metrics(reader)["agloom.executions"] == [
        ({"agloom.execution.status": "completed", "agloom.topology": "react"}, 1)
    ]


def test_rejects_both_meter_and_meter_provider() -> None:
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    with pytest.raises(ValueError, match="cannot both"):
        OpenTelemetryObserver(meter=provider.get_meter("host"), meter_provider=provider)
