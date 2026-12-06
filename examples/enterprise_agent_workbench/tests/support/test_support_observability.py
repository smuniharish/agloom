from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

import pytest
from backend.app import create_app
from backend.chatbot.service import Draft
from backend.chatbot.store import Store
from backend.observability import (
    AppTelemetry,
    start_telemetry,
)
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from agloom import (
    LoggingObserver,
    Observer,
    OpenTelemetryObserver,
    PolicyManager,
)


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


def test_application_passes_its_observers_to_the_agent(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGLOOM_OBSERVABILITY_ENABLED", "true")
    received: list[tuple[Observer, ...]] = []

    class Drafter:
        async def draft(
            self, messages: Sequence[BaseMessage], *, conversation_id: str
        ) -> Draft:
            return Draft(
                answer="Unused items can be returned. [POL-RETURNS]",
                policy_ids=["POL-RETURNS"],
            )

        def close(self) -> None:
            for observer in received[0]:
                observer.shutdown()

    def factory(_: Store, __: PolicyManager, observers: Sequence[Observer]) -> Drafter:
        received.append(tuple(observers))
        return Drafter()

    with TestClient(create_app(support_store=store, drafter_factory=factory)) as client:
        assert client.get("/api/chat/health").json()["observability"]["enabled"] is True
        assert client.post("/api/chat", json={"message": "return policy"}).is_success
    observers = received[0]
    assert [type(observer) for observer in observers] == [
        LoggingObserver,
        OpenTelemetryObserver,
    ]


def test_metrics_are_labeled_with_the_explicit_topology(
    store: Store,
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

    draft = {
        "answer": "Unused items can be returned within 30 days. [POL-RETURNS]",
        "policy_ids": ["POL-RETURNS"],
    }
    model = scripted_model(
        AIMessage(content=f"<xstructured>{json.dumps(draft)}</xstructured>")
    )
    monkeypatch.setattr("backend.chatbot.service.chat_model", lambda: model)
    monkeypatch.setattr("backend.app.start_telemetry", recording_start)
    with TestClient(create_app(support_store=store)) as client:
        reply = client.post("/api/chat", json={"message": "What is the return policy?"})
        assert reply.is_success, reply.text
        executions = points(reader, "agloom.executions")
    assert (
        {"agloom.execution.status": "completed", "agloom.topology": "react"},
        1,
    ) in executions
    assert started[0].telemetry is not None
    started[0].shutdown()
