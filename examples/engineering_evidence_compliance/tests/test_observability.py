"""Application telemetry both areas share: Agloom observers and OpenTelemetry."""

from __future__ import annotations

import socket

import pytest
from backend.observability import AUDITS_METRIC, SERVICE_NAME, start_telemetry
from backend.settings import Settings
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from agloom import AgentEvent, LangfuseObserver, LoggingObserver, OpenTelemetryObserver

from .doubles import metric_value

BASE = {"DATABASE_URL": "postgresql://db.invalid/x"}
DISABLED = Settings.from_environment(BASE)
ENABLED = Settings.from_environment({**BASE, "METRICS_ENABLED": "true"})


def test_telemetry_is_disabled_by_default() -> None:
    telemetry = start_telemetry(DISABLED, environ={})

    assert telemetry.observers == ()
    assert telemetry.telemetry is None
    assert telemetry.status() == {"enabled": False, "otlp": False, "langfuse": False}
    telemetry.audits.add(1, {"verdict": "fail"})
    telemetry.shutdown()
    telemetry.shutdown()


def test_agloom_and_audit_metrics_are_recorded() -> None:
    reader = InMemoryMetricReader()
    telemetry = start_telemetry(ENABLED, environ={}, metric_readers=(reader,))
    assert [type(observer) for observer in telemetry.observers] == [
        LoggingObserver,
        OpenTelemetryObserver,
    ]
    for name in ("ExecutionStarted", "TopologySelected", "ExecutionFailed"):
        telemetry.observers[1].on_event(
            AgentEvent(name=name, agent_id="a", run_id="r", topology="react")
        )
    telemetry.audits.add(1, {"verdict": "fail"})

    failed = {"agloom.execution.status": "failed", "agloom.topology": "react"}
    assert metric_value(reader, "agloom.executions", failed) == 1
    assert metric_value(reader, "agloom.executions.active", {}) == 0
    assert metric_value(reader, AUDITS_METRIC, {"verdict": "fail"}) == 1
    assert telemetry.status() == {"enabled": True, "otlp": False, "langfuse": False}
    data = reader.get_metrics_data()
    assert data is not None
    resource = data.resource_metrics[0].resource
    assert resource.attributes["service.name"] == SERVICE_NAME
    assert resource.attributes["service.instance.id"] == f"{socket.gethostname()}/api"
    telemetry.shutdown()
    telemetry.shutdown()


def test_completed_executions_and_events_are_counted() -> None:
    reader = InMemoryMetricReader()
    telemetry = start_telemetry(ENABLED, environ={}, metric_readers=(reader,))
    for name in ("ExecutionStarted", "TopologySelected", "ExecutionCompleted"):
        telemetry.observers[1].on_event(
            AgentEvent(name=name, agent_id="a", run_id="r", topology="react")
        )

    completed = {"agloom.execution.status": "completed", "agloom.topology": "react"}
    started = {"agloom.event.name": "ExecutionStarted", "agloom.topology": "react"}
    assert metric_value(reader, "agloom.executions", completed) == 1
    assert metric_value(reader, "agloom.events", started) == 1
    assert metric_value(reader, "agloom.executions.active", {}) == 0
    telemetry.shutdown()


@pytest.mark.parametrize(
    ("endpoint", "insecure", "expected"),
    [
        ("http://otel-collector:4317", "true", True),
        ("http://otel-collector:4317", None, True),
        ("https://collector.example:4317", "false", False),
    ],
)
def test_the_otlp_endpoint_configures_the_exporter(
    endpoint: str, insecure: str | None, expected: bool
) -> None:
    environ = {"OTEL_EXPORTER_OTLP_ENDPOINT": endpoint, "OTEL_SERVICE_NAME": "auditor"}
    if insecure is not None:
        environ["OTEL_EXPORTER_OTLP_INSECURE"] = insecure
    telemetry = start_telemetry(ENABLED, environ=environ)
    try:
        assert telemetry.telemetry is not None
        config = telemetry.telemetry.config
        assert config.otlp_endpoint == endpoint
        assert config.otlp_insecure is expected
        assert config.service_name == "auditor"
        assert telemetry.status()["otlp"] is True
    finally:
        telemetry.shutdown()


def test_an_invalid_otlp_insecure_flag_is_rejected() -> None:
    with pytest.raises(ValueError, match="OTEL_EXPORTER_OTLP_INSECURE"):
        start_telemetry(ENABLED, environ={"OTEL_EXPORTER_OTLP_INSECURE": "maybe"})


def test_langfuse_is_enabled_by_a_complete_key_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")
    telemetry = start_telemetry(
        ENABLED,
        environ={
            "LANGFUSE_PUBLIC_KEY": "pk-lf-test",
            "LANGFUSE_SECRET_KEY": "sk-lf-test",
            "LANGFUSE_BASE_URL": "http://127.0.0.1:9",
        },
    )
    try:
        assert isinstance(telemetry.langfuse, LangfuseObserver)
        assert telemetry.observers[-1] is telemetry.langfuse
        assert telemetry.status()["langfuse"] is True
    finally:
        telemetry.shutdown()


@pytest.mark.parametrize(
    "key",
    [{"LANGFUSE_SECRET_KEY": "sk-lf-test"}, {"LANGFUSE_PUBLIC_KEY": "pk-lf-test"}],
)
def test_a_single_langfuse_key_is_a_configuration_error(key: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="configured together"):
        start_telemetry(ENABLED, environ=key)
