from __future__ import annotations

from collections.abc import Mapping

import pytest
from backend.app import create_app
from backend.observability import AppTelemetry
from fastapi.testclient import TestClient

from agloom import AgentEvent, Observer


class RecordingObserver(Observer):
    def __init__(self, application_id: str) -> None:
        self.application_id = application_id
        self.shut_down = False

    def on_event(self, event: AgentEvent) -> None:
        return

    def shutdown(self) -> None:
        self.shut_down = True


def test_health_aggregates_every_area(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EXPLABS_API_KEY", raising=False)
    monkeypatch.delenv("AGLOOM_OBSERVABILITY_ENABLED", raising=False)
    with TestClient(create_app()) as http:
        health = http.get("/api/health").json()
    assert health["status"] == "unconfigured"
    assert health["model_configured"] is False
    assert health["observability"]["enabled"] is False
    assert set(health["areas"]) == {"knowledge", "support", "rca"}
    assert health["areas"]["knowledge"]["documents"] == 6
    assert health["areas"]["support"]["customers"] >= 1
    assert health["areas"]["rca"]["incidents"] == 2
    assert health["agloom_features"] == [
        "react",
        "local_tools",
        "policy_governed_tools",
        "grounded_citations",
        "conversation_context",
        "structured_output",
        "behavior_guardrails",
        "feedback",
        "pipeline",
        "pipeline_stages",
        "evidence_validation",
    ]


def test_health_reports_a_configured_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXPLABS_API_KEY", "test-only-key")
    with TestClient(create_app()) as http:
        health = http.get("/api/health").json()
    assert health["status"] == "ok"
    assert all(area["status"] == "ok" for area in health["areas"].values())


def test_each_area_publishes_its_own_governance() -> None:
    with TestClient(create_app()) as http:
        policies = {
            area: http.get(f"/api/{area}/governance").json()["tool_policy"]["version"]
            for area in ("knowledge", "chat", "rca")
        }
    assert policies == {
        "knowledge": "enterprise-knowledge-assistant-v1",
        "chat": "qa-customer-chatbot-v1",
        "rca": "rca-generator-v1",
    }


@pytest.mark.parametrize("failing_observer", [False, True])
def test_shutdown_releases_every_area_observer(
    monkeypatch: pytest.MonkeyPatch, failing_observer: bool
) -> None:
    created: list[RecordingObserver] = []
    telemetry_shutdown: list[bool] = []

    class FailingObserver(RecordingObserver):
        def shutdown(self) -> None:
            super().shutdown()
            raise RuntimeError("observer shutdown failed")

    class RecordingTelemetry(AppTelemetry):
        def observers(self, metadata: Mapping[str, str]) -> tuple[Observer, ...]:
            application = metadata["application_id"]
            observer = (
                FailingObserver(application)
                if failing_observer and application == "rca-generator"
                else RecordingObserver(application)
            )
            created.append(observer)
            return (observer,)

        def shutdown(self) -> None:
            telemetry_shutdown.append(True)

    monkeypatch.setattr(
        "backend.app.start_telemetry", lambda *_, **__: RecordingTelemetry()
    )

    def exercise() -> None:
        with TestClient(create_app()) as http:
            assert http.get("/api/health").is_success
            assert not any(observer.shut_down for observer in created)

    if failing_observer:
        with pytest.raises(RuntimeError, match="observer shutdown failed"):
            exercise()
    else:
        exercise()
    assert [observer.application_id for observer in created] == [
        "enterprise-knowledge-assistant",
        "qa-customer-chatbot",
        "rca-generator",
    ]
    assert all(observer.shut_down for observer in created)
    assert telemetry_shutdown == [True]


def test_cors_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    preflight = {
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "X-Review-Token",
    }
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    with TestClient(create_app()) as http:
        closed = http.options("/api/rca/analyze", headers=preflight)
    assert "access-control-allow-origin" not in closed.headers
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
    with TestClient(create_app()) as http:
        allowed = http.options("/api/rca/analyze", headers=preflight)
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
