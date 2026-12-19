"""Tests for the OpenTelemetry event bridge and application-owned telemetry."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent import futures
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from typing import Any

import grpc
import pytest
from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from opentelemetry import trace
from opentelemetry.proto.collector.metrics.v1 import (
    metrics_service_pb2,
    metrics_service_pb2_grpc,
)
from opentelemetry.proto.collector.trace.v1 import (
    trace_service_pb2,
    trace_service_pb2_grpc,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    InMemoryMetricReader,
    MetricExporter,
    MetricExportResult,
    MetricsData,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode

from agloom import (
    AgentConfig,
    ObservabilityConfig,
    Telemetry,
    TelemetryConfig,
    TopologyConfig,
    create_agent,
)
from agloom.observability.events import AgentEvent, EventName
from agloom.observability.opentelemetry import OpenTelemetryObserver
from helpers import Call, ScriptedChatModel, analysis, tool_call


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
    (duration,) = [
        metric.data.data_points[0]
        for resource in reader.get_metrics_data().resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == "agloom.execution.duration"
    ]
    assert list(duration.explicit_bounds[:2]) == [0.1, 0.25]
    assert duration.explicit_bounds[-1] == 1800
    assert metrics["agloom.executions.active"] == [({}, 0)]
    assert metrics["agloom.policy.actions"] == [
        ({"agloom.policy.outcome": "denied"}, 1)
    ]
    assert metrics["agloom.loop.iterations"] == [
        ({"agloom.loop.progress": "unknown", "agloom.topology": "planner"}, 1)
    ]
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


def test_terminated_executions_report_their_status() -> None:
    observer, exporter, reader = _observer()

    for run_id, status in (("p", "partial"), ("t", "terminated")):
        observer.on_event(_event(EventName.EXECUTION_STARTED, run_id=run_id))
        observer.on_event(
            AgentEvent(
                name=EventName.EXECUTION_TERMINATED,
                agent_id="agent",
                run_id=run_id,
                payload={"status": status},
            )
        )

    assert all(
        span.status.status_code != StatusCode.ERROR
        for span in exporter.get_finished_spans()
    )
    assert sorted(
        attrs["agloom.execution.status"]
        for attrs, _ in _metrics(reader)["agloom.executions"]
    ) == ["partial", "terminated"]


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


def _loop_event(name: str, **payload: object) -> AgentEvent:
    return AgentEvent(
        name=name, agent_id="agent", run_id="run", topology="react", payload=payload
    )


def test_loop_metrics_use_only_loop_engineering_enum_values() -> None:
    observer, _, reader = _observer()

    observer.on_event(
        _loop_event(
            EventName.LOOP_ITERATION_COMPLETED,
            progress_status="progress",
            action="continue",
        )
    )
    observer.on_event(
        _loop_event(
            EventName.LOOP_ITERATION_COMPLETED,
            progress_status="user-42-free-text",
            action={"unhashable": True},
        )
    )
    observer.on_event(
        _loop_event(EventName.LOOP_COMPLETED, termination_reason="objective_satisfied")
    )
    observer.on_event(_loop_event(EventName.LOOP_TERMINATED, termination_reason=None))

    metrics = _metrics(reader)
    assert sorted(
        attrs["agloom.loop.progress"] for attrs, _ in metrics["agloom.loop.iterations"]
    ) == ["progress", "unknown"]
    assert sorted(
        (attrs["agloom.loop.action"], value)
        for attrs, value in metrics["agloom.loop.decisions"]
    ) == [("continue", 1), ("unknown", 1)]
    assert sorted(
        attrs["agloom.loop.termination_reason"]
        for attrs, _ in metrics["agloom.loop.terminations"]
    ) == ["objective_satisfied", "unknown"]


def test_metric_cardinality_is_bounded_for_unbounded_identifiers() -> None:
    observer, _, reader = _observer()
    for index in range(200):
        run = f"run-{index}"
        observer.on_event(_event(EventName.EXECUTION_STARTED, run_id=run))
        observer.on_event(
            AgentEvent(
                name=EventName.ACTION_EXECUTED,
                agent_id=f"agent-{index}",
                run_id=run,
                payload={"tool": f"tool-{index}", "user_id": f"user-{index}"},
            )
        )
        observer.on_event(_event(EventName.EXECUTION_COMPLETED, run_id=run))

    metrics = _metrics(reader)
    assert len(metrics["agloom.executions"]) == 1
    assert metrics["agloom.policy.actions"] == [
        ({"agloom.policy.outcome": "executed"}, 200)
    ]
    values = {
        str(value)
        for points in metrics.values()
        for attrs, _ in points
        for value in attrs.values()
    }
    assert not any(
        value.startswith(("run-", "agent-", "tool-", "user-")) for value in values
    )


class _Collector(
    metrics_service_pb2_grpc.MetricsServiceServicer,
    trace_service_pb2_grpc.TraceServiceServicer,
):
    def __init__(self) -> None:
        self.metric_names: set[str] = set()
        self.span_names: set[str] = set()
        self.services: set[str] = set()

    def Export(self, request: Any, context: Any) -> Any:
        if isinstance(request, metrics_service_pb2.ExportMetricsServiceRequest):
            for resource in request.resource_metrics:
                self.services.update(
                    attribute.value.string_value
                    for attribute in resource.resource.attributes
                    if attribute.key == "service.name"
                )
                for scope in resource.scope_metrics:
                    self.metric_names.update(metric.name for metric in scope.metrics)
            return metrics_service_pb2.ExportMetricsServiceResponse()
        for resource in request.resource_spans:
            for scope in resource.scope_spans:
                self.span_names.update(span.name for span in scope.spans)
        return trace_service_pb2.ExportTraceServiceResponse()


@pytest.fixture
def collector() -> Iterator[tuple[_Collector, int]]:
    received = _Collector()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    metrics_service_pb2_grpc.add_MetricsServiceServicer_to_server(received, server)
    trace_service_pb2_grpc.add_TraceServiceServicer_to_server(received, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    yield received, port
    server.stop(grace=None)


def test_telemetry_exports_metrics_and_traces_over_otlp(
    collector: tuple[_Collector, int],
    model: Callable[..., ScriptedChatModel],
) -> None:
    received, port = collector
    config = TelemetryConfig(
        service_name="agloom-tests",
        service_version="3.0.0",
        otlp_endpoint=f"http://127.0.0.1:{port}",
        otlp_insecure=True,
        export_interval_seconds=60,
    )
    with Telemetry(config) as telemetry:
        create_agent(
            AgentConfig(
                model=model(None, "ok"),
                topology=TopologyConfig(pattern="react"),
                observability=ObservabilityConfig(observers=[telemetry.observer()]),
            )
        ).invoke("hi")
        assert telemetry.force_flush()

    assert {"agloom.events", "agloom.executions", "agloom.execution.duration"} <= (
        received.metric_names
    )
    assert {"agloom.execution", "agloom.event"} <= received.span_names
    assert received.services == {"agloom-tests"}


def test_telemetry_never_replaces_global_providers_and_shuts_down_once() -> None:
    tracer_provider = trace.get_tracer_provider()
    reader = InMemoryMetricReader()
    telemetry = Telemetry(TelemetryConfig(metric_readers=(reader,)))
    telemetry.observer().on_event(_event(EventName.AGENT_CREATED))

    assert trace.get_tracer_provider() is tracer_provider
    assert telemetry.tracer_provider is not tracer_provider
    telemetry.shutdown()
    telemetry.shutdown()
    assert trace.get_tracer_provider() is tracer_provider


@pytest.mark.parametrize("tracer_raises", [True, False])
def test_telemetry_flush_tries_meter_after_trace_failure(
    tracer_raises: bool,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls: list[tuple[str, float]] = []

    def flush_traces(timeout_millis: int) -> bool:
        calls.append(("tracer", timeout_millis))
        if tracer_raises:
            raise RuntimeError("tracer unavailable")
        return False

    def flush_metrics(timeout_millis: float) -> bool:
        calls.append(("meter", timeout_millis))
        return True

    with Telemetry(TelemetryConfig(export_timeout_seconds=2)) as telemetry:
        monkeypatch.setattr(telemetry.tracer_provider, "force_flush", flush_traces)
        monkeypatch.setattr(telemetry.meter_provider, "force_flush", flush_metrics)
        assert not telemetry.force_flush()

    assert calls == [("tracer", 2000), ("meter", 2000)]
    (record,) = caplog.records
    assert record.name == "agloom.observability"
    assert "tracer provider" in record.getMessage()
    assert (record.exc_info is not None) == tracer_raises


class _FailingLifecycleReader(InMemoryMetricReader):
    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        raise RuntimeError("metric reader cannot flush")

    def shutdown(self, timeout_millis: float = 30_000, **kwargs: Any) -> None:
        raise RuntimeError("metric reader cannot shut down")


def test_telemetry_reports_both_flush_failures(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail_tracer_flush(timeout_millis: int) -> bool:
        raise RuntimeError("tracer cannot flush")

    telemetry = Telemetry(TelemetryConfig(metric_readers=(_FailingLifecycleReader(),)))
    monkeypatch.setattr(telemetry.tracer_provider, "force_flush", fail_tracer_flush)
    try:
        assert not telemetry.force_flush()
        assert [
            record.getMessage()
            for record in caplog.records
            if record.name == "agloom.observability" and record.exc_info is not None
        ] == [
            "telemetry tracer provider failed to flush",
            "telemetry meter provider failed to flush",
        ]
    finally:
        with pytest.raises(Exception, match="metric reader cannot shut down"):
            telemetry.shutdown()


@pytest.mark.parametrize("meter_raises", [True, False])
def test_telemetry_shutdown_tries_both_providers_only_once(
    meter_raises: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    telemetry = Telemetry(TelemetryConfig())
    shutdown_tracer = telemetry.tracer_provider.shutdown
    shutdown_meter = telemetry.meter_provider.shutdown
    calls: list[str] = []
    tracer_error = RuntimeError("tracer cleanup failed")
    meter_error = RuntimeError("meter cleanup failed")

    def close_tracer() -> None:
        calls.append("tracer")
        shutdown_tracer()
        raise tracer_error

    def close_meter() -> None:
        calls.append("meter")
        shutdown_meter()
        if meter_raises:
            raise meter_error

    monkeypatch.setattr(telemetry.tracer_provider, "shutdown", close_tracer)
    monkeypatch.setattr(telemetry.meter_provider, "shutdown", close_meter)
    expected_error = ExceptionGroup if meter_raises else RuntimeError
    with pytest.raises(expected_error) as raised:
        telemetry.shutdown()

    if isinstance(raised.value, ExceptionGroup):
        assert raised.value.exceptions == (tracer_error, meter_error)
    else:
        assert raised.value is tracer_error
    telemetry.shutdown()
    assert calls == ["tracer", "meter"]


async def test_telemetry_shutdown_failure_does_not_skip_async_lifespan_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    telemetry = Telemetry(TelemetryConfig(metric_readers=(_FailingLifecycleReader(),)))
    shutdown_tracer = telemetry.tracer_provider.shutdown
    calls: list[str] = []

    def close_tracer() -> None:
        calls.append("tracer")
        shutdown_tracer()
        raise RuntimeError("tracer cleanup failed")

    async def close_host_resource() -> None:
        await asyncio.sleep(0)
        calls.append("host")

    monkeypatch.setattr(telemetry.tracer_provider, "shutdown", close_tracer)
    stack = AsyncExitStack()
    stack.push_async_callback(close_host_resource)
    stack.callback(telemetry.shutdown)
    with pytest.raises(ExceptionGroup) as raised:
        await stack.aclose()

    tracer_error, meter_error = raised.value.exceptions
    assert str(tracer_error) == "tracer cleanup failed"
    assert "metric reader cannot shut down" in str(meter_error)
    telemetry.shutdown()
    assert calls == ["tracer", "host"]


def test_telemetry_config_hides_secrets_and_runtime_objects() -> None:
    reader = InMemoryMetricReader()
    config = TelemetryConfig(
        otlp_endpoint="https://collector.example:4317",
        otlp_headers={"authorization": "Bearer top-secret"},
        metric_readers=(reader,),
    )

    assert "top-secret" not in repr(config)
    dumped = config.model_dump(mode="json")
    assert "top-secret" not in str(dumped)
    assert "metric_readers" not in dumped
    with pytest.raises(ValueError, match="extra"):
        TelemetryConfig.model_validate({"unknown": 1})
    with pytest.raises(ValueError, match="blank"):
        TelemetryConfig(otlp_endpoint=" ")
    with pytest.raises(ValueError, match="finite"):
        TelemetryConfig(trace_sample_ratio=float("nan"))


def test_telemetry_sampling_ratio_drops_root_traces() -> None:
    exporter = InMemorySpanExporter()
    telemetry = Telemetry(
        TelemetryConfig(
            trace_sample_ratio=0, span_processors=(SimpleSpanProcessor(exporter),)
        )
    )
    observer = telemetry.observer()
    observer.on_event(_event(EventName.EXECUTION_STARTED))
    observer.on_event(_event(EventName.EXECUTION_COMPLETED))
    telemetry.shutdown()
    assert exporter.get_finished_spans() == ()


class _FailingSpanExporter(SpanExporter):
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        raise ConnectionError("collector unavailable")


class _FailingMetricExporter(MetricExporter):
    def __init__(self) -> None:
        super().__init__()

    def export(
        self, metrics_data: MetricsData, timeout_millis: float = 10_000, **kwargs: Any
    ) -> MetricExportResult:
        raise ConnectionError("collector unavailable")

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        return True

    def shutdown(self, timeout_millis: float = 30_000, **kwargs: Any) -> None:
        return None


def test_exporter_failures_never_break_agent_execution(
    model: Callable[..., ScriptedChatModel],
) -> None:
    config = TelemetryConfig(
        span_processors=(SimpleSpanProcessor(_FailingSpanExporter()),),
        metric_readers=(
            PeriodicExportingMetricReader(
                _FailingMetricExporter(), export_interval_millis=60_000
            ),
        ),
    )
    with Telemetry(config) as telemetry:
        agent = create_agent(
            AgentConfig(
                model=model(None, "ok"),
                topology=TopologyConfig(pattern="react"),
                observability=ObservabilityConfig(observers=[telemetry.observer()]),
            )
        )
        result = agent.invoke("hi")
        telemetry.force_flush()
    assert result.content == "ok"


def test_unreachable_otlp_endpoint_does_not_block_shutdown() -> None:
    telemetry = Telemetry(
        TelemetryConfig(
            otlp_endpoint="http://127.0.0.1:9",
            otlp_insecure=True,
            export_timeout_seconds=0.5,
        )
    )
    observer = telemetry.observer()
    observer.on_event(_event(EventName.EXECUTION_STARTED))
    observer.on_event(_event(EventName.EXECUTION_COMPLETED))
    started = time.monotonic()
    telemetry.shutdown()
    assert time.monotonic() - started < 15


async def test_agents_share_one_telemetry_provider_concurrently(
    model: Callable[..., ScriptedChatModel],
) -> None:
    reader = InMemoryMetricReader()
    with Telemetry(TelemetryConfig(metric_readers=(reader,))) as telemetry:
        agents = [
            create_agent(
                AgentConfig(
                    model=model(None, *["ok"] * 5),
                    topology=TopologyConfig(pattern="react"),
                    observability=ObservabilityConfig(observers=[telemetry.observer()]),
                )
            )
            for _ in range(4)
        ]
        await asyncio.gather(
            *(agent.ainvoke(f"hi {n}") for agent in agents for n in range(5))
        )
        metrics = _metrics(reader)
    assert metrics["agloom.executions"] == [
        ({"agloom.execution.status": "completed", "agloom.topology": "react"}, 20)
    ]
    assert metrics["agloom.executions.active"] == [({}, 0)]


def test_agent_invoked_from_a_tool_nests_under_the_calling_execution(
    model: Callable[..., ScriptedChatModel],
) -> None:
    provider, exporter = make_provider()
    inner = create_agent(
        AgentConfig(
            model=model(None, "inner answer"),
            topology=TopologyConfig(pattern="react"),
            observability=ObservabilityConfig(
                observers=[OpenTelemetryObserver(tracer_provider=provider)]
            ),
        )
    )

    @tool
    def delegate() -> str:
        """Ask the specialist agent."""
        return inner.invoke("specialist question").text

    def respond(call: Call) -> Any:
        if call.wants("TaskAnalysis"):
            return analysis()
        if isinstance(call.last, ToolMessage):
            return "outer answer"
        return tool_call("delegate")

    outer = create_agent(
        AgentConfig(
            model=model(respond),
            tools=[delegate],
            topology=TopologyConfig(pattern="react"),
            observability=ObservabilityConfig(
                observers=[OpenTelemetryObserver(tracer_provider=provider)]
            ),
        )
    )

    assert outer.invoke("question").text == "outer answer"
    executions = [
        span
        for span in exporter.get_finished_spans()
        if span.name == "agloom.execution"
    ]
    by_agent = {span.attributes["agloom.agent.id"]: span for span in executions}
    parent, child = by_agent[outer.id], by_agent[inner.id]
    assert child.parent is not None
    assert child.parent.span_id == parent.context.span_id
    assert child.context.trace_id == parent.context.trace_id
    assert (
        child.attributes["agloom.parent_run.id"] == parent.attributes["agloom.run.id"]
    )
    assert parent.parent is None


async def test_failed_async_nested_execution_nests_and_leaves_no_registry_entry(
    model: Callable[..., ScriptedChatModel],
) -> None:
    from agloom.observability import opentelemetry as otel

    def fail(call: Call) -> Any:
        raise RuntimeError("specialist unavailable")

    provider, exporter = make_provider()
    inner = create_agent(
        AgentConfig(
            model=model(fail),
            topology=TopologyConfig(pattern="react"),
            observability=ObservabilityConfig(
                observers=[OpenTelemetryObserver(tracer_provider=provider)]
            ),
        )
    )

    @tool
    async def delegate() -> str:
        """Ask the specialist agent."""
        try:
            return (await inner.ainvoke("specialist question")).text
        except Exception:
            return "specialist failed"

    def respond(call: Call) -> Any:
        if call.wants("TaskAnalysis"):
            return analysis()
        if isinstance(call.last, ToolMessage):
            return "outer answer"
        return tool_call("delegate")

    outer = create_agent(
        AgentConfig(
            model=model(respond),
            tools=[delegate],
            topology=TopologyConfig(pattern="react"),
            observability=ObservabilityConfig(
                observers=[OpenTelemetryObserver(tracer_provider=provider)]
            ),
        )
    )

    assert (await outer.ainvoke("question")).text == "outer answer"
    by_agent = {
        span.attributes["agloom.agent.id"]: span
        for span in exporter.get_finished_spans()
        if span.name == "agloom.execution"
    }
    parent, child = by_agent[outer.id], by_agent[inner.id]
    assert child.parent is not None
    assert child.parent.span_id == parent.context.span_id
    assert child.status.status_code is StatusCode.ERROR
    assert otel._EXECUTIONS == {}


def test_a_finished_observer_keeps_another_observers_span_for_the_same_run() -> None:
    first, _, _ = _observer()
    second, second_exporter, _ = _observer()
    first.on_event(_event(EventName.EXECUTION_STARTED, run_id="shared"))
    second.on_event(_event(EventName.EXECUTION_STARTED, run_id="shared"))
    first.on_event(_event(EventName.EXECUTION_COMPLETED, run_id="shared"))

    second.on_event(
        AgentEvent(
            name=EventName.EXECUTION_STARTED,
            agent_id="inner",
            run_id="nested",
            payload={"parent_run_id": "shared"},
        )
    )
    second.on_event(_event(EventName.EXECUTION_COMPLETED, run_id="nested"))
    second.on_event(_event(EventName.EXECUTION_COMPLETED, run_id="shared"))

    spans = {
        span.attributes["agloom.run.id"]: span
        for span in second_exporter.get_finished_spans()
        if span.name == "agloom.execution"
    }
    nested, shared = spans["nested"], spans["shared"]
    assert nested.parent is not None
    assert nested.parent.span_id == shared.context.span_id
