"""Runtime events and observers."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from typing import Any

import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

import agloom
from agloom import (
    AgentConfig,
    AgentEvent,
    ConfigurationError,
    EventName,
    LangfuseObserver,
    LoggingObserver,
    ObservabilityConfig,
    Observer,
    Telemetry,
    TelemetryConfig,
    TopologyConfig,
    create_agent,
)
from agloom.observability.base import CompositeObserver, compose_observers
from helpers import Call, ScriptedChatModel, analysis


def event(name: str, run_id: str = "run", **payload: Any) -> AgentEvent:
    topology = payload.pop("topology", None)
    return AgentEvent(
        name=name, agent_id="agent", run_id=run_id, topology=topology, payload=payload
    )


def test_import_defers_optional_heavy_dependencies() -> None:
    probe = """
import sys
import agloom

assert {"Agent", "AgentConfig", "create_agent"} <= set(dir(agloom))
print(sorted({"grpc", "numpy"} & sys.modules.keys()))
from agloom import Agent, AgentConfig, create_agent
from agloom.agent import Agent as RuntimeAgent, create_agent as runtime_create_agent
from agloom.config import AgentConfig as RuntimeAgentConfig

assert Agent is RuntimeAgent
assert AgentConfig is RuntimeAgentConfig
assert create_agent is runtime_create_agent
"""
    completed = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "[]"
    assert "AgentConfig" in dir(agloom)


def test_events_are_immutable_and_named_uniquely() -> None:
    recorded = event(EventName.LOOP_COMPLETED, iterations=2)
    with pytest.raises(TypeError):
        recorded.payload["iterations"] = 3  # type: ignore[index]
    assert recorded.timestamp.tzinfo is not None
    assert len({member.value for member in EventName}) == len(EventName)


def test_event_payloads_are_deeply_immutable_and_json_compatible() -> None:
    import json

    selected = ["a"]
    details = {"selected": selected, "limits": {"tools": 1}}
    recorded = event(EventName.CAPABILITIES_ROUTED, details=details)
    selected.append("b")
    details["limits"]["tools"] = 9
    assert recorded.payload["details"] == {"selected": ["a"], "limits": {"tools": 1}}
    with pytest.raises(TypeError):
        recorded.payload["details"]["selected"].append("c")
    with pytest.raises(TypeError):
        recorded.payload["details"]["limits"]["tools"] = 2
    assert json.loads(json.dumps(dict(recorded.payload))) == {
        "details": {"selected": ["a"], "limits": {"tools": 1}}
    }


class Failing(Observer):
    def on_event(self, event: AgentEvent) -> None:
        raise RuntimeError("down")

    def flush(self) -> None:
        raise RuntimeError("down")

    def shutdown(self) -> None:
        raise RuntimeError("down")


def test_composition_isolates_failures(caplog: pytest.LogCaptureFixture) -> None:
    seen: list[str] = []
    composite = compose_observers([Failing(), lambda item: seen.append(item.name)])
    assert isinstance(composite, CompositeObserver)
    assert len(composite.observers) == 2
    composite.on_event(event(EventName.AGENT_CREATED))
    composite.flush()
    composite.shutdown()
    assert seen == [EventName.AGENT_CREATED]
    assert "failed to record" in caplog.text
    assert "failed to flush" in caplog.text
    assert "failed to shut down" in caplog.text
    assert composite.callback_handlers == ()
    with pytest.raises(TypeError, match="Observer instances or callables"):
        compose_observers([42])  # type: ignore[list-item]


def test_logging_observer_levels() -> None:
    class Logger:
        def __init__(self) -> None:
            self.records: list[tuple[str, dict[str, Any]]] = []

        def info(self, message: str, **fields: Any) -> None:
            self.records.append(("info", fields))

        def warning(self, message: str, **fields: Any) -> None:
            self.records.append(("warning", fields))

    logger = Logger()
    observer = LoggingObserver(logger)
    observer.on_event(event(EventName.EXECUTION_STARTED))
    observer.on_event(event(EventName.TOOL_CALL_DENIED, tool="delete"))
    assert [level for level, _ in logger.records] == ["info", "warning"]
    assert logger.records[1][1]["payload"] == {"tool": "delete"}
    LoggingObserver().on_event(event(EventName.AGENT_CREATED))


def test_agent_metrics_are_labeled_with_the_topology(
    model: Callable[..., ScriptedChatModel],
) -> None:
    reader = InMemoryMetricReader()
    with Telemetry(TelemetryConfig(metric_readers=(reader,))) as telemetry:
        agent = create_agent(
            AgentConfig(
                model=model(None, "ok"),
                topology=TopologyConfig(pattern="react"),
                observability=ObservabilityConfig(observers=[telemetry.observer()]),
            )
        )
        agent.invoke("hi")
        data = reader.get_metrics_data()
    assert data is not None
    points = [
        dict(point.attributes or {})
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == "agloom.executions"
        for point in metric.data.data_points
    ]
    assert points == [
        {"agloom.execution.status": "completed", "agloom.topology": "react"}
    ]


class FakeLangfuse:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.flushed = 0
        self.closed = 0

    def create_trace_id(self, *, seed: str) -> str:
        return f"trace-{seed}"

    def create_event(self, **fields: Any) -> None:
        self.events.append(fields)

    def flush(self) -> None:
        self.flushed += 1

    def shutdown(self) -> None:
        self.closed += 1


class TestLangfuse:
    def test_records_events_with_levels(self) -> None:
        client = FakeLangfuse()
        handler = object()
        observer = LangfuseObserver(
            client=client,  # type: ignore[arg-type]
            callback_handler=handler,  # type: ignore[arg-type]
            event_metadata={"service": "tests"},
        )
        observer.on_event(event(EventName.EXECUTION_STARTED, run_id="r"))
        observer.on_event(event(EventName.EXECUTION_FAILED, run_id="r", error="Boom"))
        observer.on_event(event(EventName.TOOL_CALL_DENIED, run_id="r", tool="t"))
        levels = [item["level"] for item in client.events]
        assert levels == ["DEFAULT", "ERROR", "WARNING"]
        assert client.events[1]["status_message"] == "Boom"
        assert client.events[0]["trace_context"] == {"trace_id": "trace-r"}
        assert client.events[0]["metadata"]["service"] == "tests"
        assert observer.callback_handlers == (handler,)
        observer.flush()
        observer.shutdown()
        assert (client.flushed, client.closed) == (1, 1)

    def test_rejects_client_with_options(self) -> None:
        with pytest.raises(ValueError, match="cannot be combined"):
            LangfuseObserver(client=FakeLangfuse(), public_key="pk")  # type: ignore[arg-type]

    def test_builds_its_own_client(self) -> None:
        observer = LangfuseObserver(
            public_key="pk-lf-test",
            secret_key="sk-lf-test",
            base_url="http://127.0.0.1:9",
            tracing_enabled=False,
        )
        assert observer.callback_handlers
        observer.shutdown()

    def test_requires_the_langfuse_extra(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(sys.modules, "langfuse", None)
        with pytest.raises(ConfigurationError, match=r"agloom\[langfuse\]"):
            LangfuseObserver(client=FakeLangfuse())  # type: ignore[arg-type]


def test_agent_events_reach_custom_observers(
    model: Callable[..., ScriptedChatModel],
) -> None:
    received: list[AgentEvent] = []

    class Recorder(Observer):
        def on_event(self, event: AgentEvent) -> None:
            received.append(event)

    def respond(call: Call) -> Any:
        return analysis() if call.wants("TaskAnalysis") else "hello"

    create_agent(
        AgentConfig(
            model=model(respond),
            observability=ObservabilityConfig(observers=[Recorder()]),
        )
    ).invoke("hi")
    names = [item.name for item in received]
    assert names[0] == EventName.AGENT_CREATED
    assert names[-1] == EventName.EXECUTION_COMPLETED
    run_ids = {item.run_id for item in received[1:]}
    assert len(run_ids) == 1
