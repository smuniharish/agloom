from __future__ import annotations

import json
import socket
from collections.abc import Callable, Sequence
from typing import Any

import pytest
from backend.app import RcaReport, create_app
from backend.observability import (
    AppTelemetry,
    langfuse_configured,
    observability_status,
    start_telemetry,
)
from backend.store import IncidentStore
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from agloom import (
    AgentEvent,
    EventName,
    LoggingObserver,
    Observer,
    OpenTelemetryObserver,
    PolicyManager,
)

METADATA = {"application_id": "rca-generator", "tenant_id": "t"}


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
    telemetry = start_telemetry(metadata=METADATA)
    assert telemetry == AppTelemetry()
    assert telemetry.telemetry is None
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
    telemetry = start_telemetry(metadata=METADATA, metric_readers=[reader])
    logging_observer, otel = telemetry.observers
    assert isinstance(logging_observer, LoggingObserver)
    assert isinstance(otel, OpenTelemetryObserver)
    assert telemetry.telemetry is not None
    config = telemetry.telemetry.config
    assert config.service_name == "rca-generator"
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


def test_otlp_endpoint_configures_the_exporter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGLOOM_OBSERVABILITY_ENABLED", "true")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4317")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_INSECURE", "true")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "rca-generator-staging")
    telemetry = start_telemetry(metadata=METADATA)
    try:
        assert telemetry.telemetry is not None
        config = telemetry.telemetry.config
        assert config.otlp_endpoint == "http://otel-collector:4317"
        assert config.otlp_insecure is True
        assert config.service_name == "rca-generator-staging"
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
    monkeypatch.setenv("AGLOOM_OBSERVABILITY_ENABLED", "on")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setattr("backend.observability.LangfuseObserver", FakeLangfuseObserver)
    telemetry = start_telemetry(metadata=METADATA)
    try:
        langfuse = telemetry.observers[-1]
        assert isinstance(langfuse, FakeLangfuseObserver)
        assert langfuse.event_metadata == METADATA
        assert observability_status()["langfuse"] is True
    finally:
        telemetry.shutdown()


def test_application_passes_its_observers_to_the_agent(
    store: IncidentStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGLOOM_OBSERVABILITY_ENABLED", "true")
    received: list[tuple[Observer, ...]] = []

    class Analyst:
        async def evidence(self, incident_id: str) -> dict[str, object]:
            return {"incident": {"id": incident_id}}

        async def report(self, prompt: str) -> RcaReport:
            raise ValueError("not needed")

        def close(self) -> None:
            for observer in received[0]:
                observer.shutdown()

    def factory(
        _: IncidentStore, __: PolicyManager, observers: Sequence[Observer]
    ) -> Analyst:
        received.append(tuple(observers))
        return Analyst()

    with TestClient(create_app(store, analyst_factory=factory)) as client:
        assert client.get("/api/health").json()["observability"]["enabled"] is True
        response = client.post("/api/analyze", json={"incident_id": "INC-2026-041"})
        assert response.status_code == 502
    observers = received[0]
    assert [type(observer) for observer in observers] == [
        LoggingObserver,
        OpenTelemetryObserver,
    ]


REPORT = {
    "incident_id": "INC-2026-052",
    "summary": "Uneven partition placement overloaded one broker.",
    "root_cause": {
        "description": "Partition reassignment concentrated load on broker-03.",
        "confidence": 0.9,
        "citations": ["INC-2026-052-I1"],
    },
    "confidence": 0.85,
    "impact": "Event ingestion was delayed.",
    "contributing_factors": [],
    "evidence": [
        {
            "claim": "broker-03 CPU reached 97% while lag peaked.",
            "confidence": 0.9,
            "citation_ids": ["INC-2026-052-M1"],
        }
    ],
    "citations": [],
    "timeline": [
        {
            "timestamp": "2026-09-23T08:47:00Z",
            "title": "Partitions redistributed",
            "citations": ["INC-2026-052-I2"],
        }
    ],
    "recommendations": [
        {"title": "Balance partitions", "action": "Alert on skew.", "priority": "high"}
    ],
}


def test_metrics_are_labeled_with_the_explicit_topology(
    store: IncidentStore,
    monkeypatch: pytest.MonkeyPatch,
    scripted_model: Callable[..., Any],
) -> None:
    monkeypatch.setenv("AGLOOM_OBSERVABILITY_ENABLED", "true")
    reader = InMemoryMetricReader()
    started: list[AppTelemetry] = []

    def recording_start(**kwargs: Any) -> AppTelemetry:
        telemetry = start_telemetry(**kwargs, metric_readers=[reader])
        started.append(telemetry)
        return telemetry

    model = scripted_model(
        AIMessage(content="Broker-03 carried most partitions."),
        AIMessage(content="CPU and lag records support the hypothesis."),
        AIMessage(content=f"<xstructured>{json.dumps(REPORT)}</xstructured>"),
    )
    monkeypatch.setattr("backend.app.chat_model", lambda: model)
    monkeypatch.setattr("backend.app.start_telemetry", recording_start)
    with TestClient(create_app(store)) as client:
        reply = client.post("/api/analyze", json={"incident_id": "INC-2026-052"})
        assert reply.is_success, reply.text
        executions = points(reader, "agloom.executions")
    assert (
        {"agloom.execution.status": "completed", "agloom.topology": "pipeline"},
        1,
    ) in executions
    assert started[0].telemetry is not None
    started[0].shutdown()
