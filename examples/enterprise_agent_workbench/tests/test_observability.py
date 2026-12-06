from __future__ import annotations

import socket
from typing import Any

import pytest
from backend.observability import (
    SERVICE_NAME,
    AppTelemetry,
    langfuse_configured,
    observability_status,
    start_telemetry,
)
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from agloom import (
    AgentEvent,
    EventName,
    LoggingObserver,
    Observer,
    OpenTelemetryObserver,
)

METADATA = {"application_id": "enterprise-knowledge-assistant", "tenant_id": "t"}


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "AGLOOM_OBSERVABILITY_ENABLED",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_INSECURE",
        "OTEL_SERVICE_NAME",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


class FakeLangfuseObserver(Observer):
    def __init__(self, *, event_metadata: dict[str, str]) -> None:
        self.event_metadata = event_metadata

    def on_event(self, event: AgentEvent) -> None:
        return


def points(reader: InMemoryMetricReader, name: str) -> list[tuple[dict[str, Any], Any]]:
    data = reader.get_metrics_data()
    if data is None:
        return []
    return [
        (dict(point.attributes or {}), getattr(point, "value", None))
        for resource_metrics in data.resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
        if metric.name == name
        for point in metric.data.data_points
    ]


def test_telemetry_is_disabled_by_default() -> None:
    telemetry = start_telemetry()
    assert telemetry == AppTelemetry()
    assert telemetry.telemetry is None
    assert telemetry.observers(METADATA) == ()
    assert observability_status() == {
        "enabled": False,
        "otlp": False,
        "langfuse": False,
    }
    telemetry.shutdown()


def test_enabled_telemetry_records_opentelemetry_metrics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGLOOM_OBSERVABILITY_ENABLED", "true")
    reader = InMemoryMetricReader()
    telemetry = start_telemetry(metric_readers=[reader])
    logging_observer, otel = telemetry.observers(METADATA)
    assert isinstance(logging_observer, LoggingObserver)
    assert isinstance(otel, OpenTelemetryObserver)
    assert telemetry.telemetry is not None
    config = telemetry.telemetry.config
    assert config.service_name == SERVICE_NAME == "enterprise-agent-workbench"
    assert config.otlp_endpoint is None
    assert config.resource_attributes == {
        "service.instance.id": f"{socket.gethostname()}/api"
    }
    assert observability_status()["otlp"] is False
    try:
        for name in (EventName.EXECUTION_STARTED, EventName.EXECUTION_COMPLETED):
            otel.on_event(AgentEvent(name=name, agent_id="a", run_id="r"))
        executions = points(reader, "agloom.executions")
    finally:
        telemetry.shutdown()
        telemetry.shutdown()
    assert [
        value
        for attributes, value in executions
        if attributes["agloom.execution.status"] == "completed"
    ] == [1]


def test_areas_share_one_set_of_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGLOOM_OBSERVABILITY_ENABLED", "true")
    reader = InMemoryMetricReader()
    telemetry = start_telemetry(metric_readers=[reader])
    try:
        _, knowledge = telemetry.observers(METADATA)
        _, rca = telemetry.observers({"application_id": "rca-generator"})
        assert knowledge is not rca
        for otel, run in ((knowledge, "k"), (rca, "r")):
            for name in (EventName.EXECUTION_STARTED, EventName.EXECUTION_COMPLETED):
                otel.on_event(AgentEvent(name=name, agent_id="a", run_id=run))
        executions = points(reader, "agloom.executions")
    finally:
        telemetry.shutdown()
    assert [
        value
        for attributes, value in executions
        if attributes["agloom.execution.status"] == "completed"
    ] == [2]


def test_otlp_endpoint_configures_the_exporter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGLOOM_OBSERVABILITY_ENABLED", "true")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4317")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_INSECURE", "true")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "workbench-staging")
    telemetry = start_telemetry()
    try:
        assert telemetry.telemetry is not None
        config = telemetry.telemetry.config
        assert config.otlp_endpoint == "http://otel-collector:4317"
        assert config.otlp_insecure is True
        assert config.service_name == "workbench-staging"
        assert observability_status() == {
            "enabled": True,
            "otlp": True,
            "langfuse": False,
        }
    finally:
        telemetry.shutdown()


def test_langfuse_keys_must_be_configured_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    with pytest.raises(RuntimeError, match="configured together"):
        langfuse_configured()


def test_langfuse_observer_is_added_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGLOOM_OBSERVABILITY_ENABLED", "yes")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setattr("backend.observability.LangfuseObserver", FakeLangfuseObserver)
    telemetry = start_telemetry()
    try:
        langfuse = telemetry.observers(METADATA)[-1]
        assert isinstance(langfuse, FakeLangfuseObserver)
        assert langfuse.event_metadata == METADATA
        assert observability_status()["langfuse"] is True
    finally:
        telemetry.shutdown()
