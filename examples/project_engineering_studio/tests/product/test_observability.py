from __future__ import annotations

import socket
from pathlib import Path

import pytest
from agloom import AgentEvent, Observer
from langchain_core.messages import AIMessage
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from backend import observability
from backend.product.execution import RunExecution
from backend.product.governance import RELEASE_TOOL
from tests.product.conftest import TEST_PRINCIPAL
from tests.product.support import RecordingBoundary, scripted, tool_call
from tests.product.test_execution import (
    MANIFEST,
    allow_releases,
    queued_run,
    services_for,
)


def points(reader: InMemoryMetricReader, name: str) -> list[tuple[dict, float]]:
    data = reader.get_metrics_data()
    if data is None:
        return []
    return [
        (dict(point.attributes or {}), point.value)
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == name
        for point in metric.data.data_points
    ]


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OBSERVABILITY_ENABLED", "true")
    for name in (
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_INSECURE",
        "OTEL_SERVICE_NAME",
    ):
        monkeypatch.delenv(name, raising=False)


def test_observability_is_off_unless_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OBSERVABILITY_ENABLED", raising=False)
    telemetry = observability.start_telemetry(database_url="postgresql://unused")
    assert telemetry.observers == ()
    assert telemetry.telemetry is None
    assert observability.observability_status() == {
        "enabled": False,
        "otlp": False,
        "langfuse": False,
    }


def test_langfuse_keys_must_be_configured_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-only")
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="configured together"):
        observability.langfuse_configured()


@pytest.mark.usefixtures("enabled")
def test_langfuse_server_comes_from_langfuse_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[dict[str, object]] = []

    class RecordingLangfuse(Observer):
        def __init__(self, **options: object) -> None:
            created.append(options)

        def on_event(self, event: AgentEvent) -> None:
            return None

    monkeypatch.setattr(observability, "LangfuseObserver", RecordingLangfuse)
    monkeypatch.delenv("AGLOOM_LANGFUSE_ENABLED", raising=False)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "public-key")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "secret-key")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://langfuse.test:3000")
    observability.start_telemetry().shutdown()

    [options] = created
    assert options["base_url"] == "http://langfuse.test:3000"
    assert options["event_metadata"] == {
        "application_id": observability.APPLICATION_ID,
        "component": "api",
    }


@pytest.mark.usefixtures("enabled")
def test_otlp_endpoint_configures_the_exporter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4317")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_INSECURE", "true")
    telemetry = observability.start_telemetry("worker")
    try:
        assert telemetry.telemetry is not None
        config = telemetry.telemetry.config
        assert config.otlp_endpoint == "http://otel-collector:4317"
        assert config.otlp_insecure is True
        assert config.service_name == "project-engineering-studio"
        assert config.resource_attributes == {
            "service.instance.id": f"{socket.gethostname()}/worker"
        }
        assert observability.observability_status()["otlp"] is True
    finally:
        telemetry.shutdown()
        telemetry.shutdown()


@pytest.mark.usefixtures("enabled")
async def test_a_run_records_agloom_metrics(tmp_path: Path) -> None:
    reader = InMemoryMetricReader()
    telemetry = observability.start_telemetry("worker", metric_readers=[reader])
    model = scripted(
        tool_call(
            "write_workspace_file", path="backend/pyproject.toml", content=MANIFEST
        ),
        tool_call("run_allowlisted_check", name="backend-test"),
        tool_call(RELEASE_TOOL, summary="observed release"),
        AIMessage(content="Release published."),
    )
    try:
        with services_for(
            tmp_path, model, RecordingBoundary(), allow_releases()
        ) as services:
            services.observers = telemetry.observers
            run_id = await queued_run(services)
            outcome = await RunExecution(services, run_id, TEST_PRINCIPAL).run()
        executions = points(reader, "agloom.executions")
    finally:
        telemetry.shutdown()

    assert outcome == "completed"
    assert (
        {"agloom.execution.status": "completed", "agloom.topology": "react"},
        1,
    ) in executions


def test_shutdown_isolates_failing_observers() -> None:
    calls: list[str] = []

    class Broken(Observer):
        def on_event(self, event: AgentEvent) -> None:
            return None

        def flush(self) -> None:
            raise RuntimeError("telemetry backend unavailable")

    class Healthy(Observer):
        def on_event(self, event: AgentEvent) -> None:
            return None

        def shutdown(self) -> None:
            calls.append("shutdown")

    telemetry = observability.AppTelemetry(observers=(Healthy(), Broken()))
    telemetry.shutdown()
    telemetry.shutdown()
    assert calls == ["shutdown"]
