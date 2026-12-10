from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from ag_ui.core import RunAgentInput
from backend.agui import RunTranslator
from backend.app import create_app
from backend.console import MAX_MESSAGES, ConsoleError, IncidentConsole
from backend.ops import Fleet
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from starlette.requests import ClientDisconnect
from starlette.types import Message, Receive, Scope, Send

from tests.conftest import ScriptedModel, call

Events = list[dict[str, Any]]


def thread(client: TestClient) -> str:
    response = client.post("/api/threads")
    assert response.status_code == 201
    return response.json()["threadId"]


def run(
    client: TestClient,
    thread_id: str,
    text: str = "Investigate checkout-api",
    *,
    resume: list[dict[str, Any]] | None = None,
    expect: int = 200,
) -> Events:
    body: dict[str, Any] = {
        "threadId": thread_id,
        "runId": f"run-{len(text)}-{bool(resume)}",
        "messages": [] if resume else [{"id": "u1", "role": "user", "content": text}],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    if resume is not None:
        body["resume"] = resume
    response = client.post(
        "/api/agent", json=body, headers={"accept": "text/event-stream"}
    )
    assert response.status_code == expect, response.text
    if expect != 200:
        return [response.json()]
    assert response.headers["content-type"].startswith("text/event-stream")
    return [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def types(events: Events) -> list[str]:
    return [e["type"] for e in events]


def assert_well_formed(events: Events) -> None:
    """Runs are bracketed and every message and tool call is closed before use."""
    assert events[0]["type"] == "RUN_STARTED"
    assert events[-1]["type"] in {"RUN_FINISHED", "RUN_ERROR"}
    open_text: set[str] = set()
    open_calls: set[str] = set()
    for event in events:
        kind = event["type"]
        if kind == "TEXT_MESSAGE_START":
            open_text.add(event["messageId"])
        elif kind == "TEXT_MESSAGE_CONTENT":
            assert event["messageId"] in open_text
            assert event["delta"]
        elif kind == "TEXT_MESSAGE_END":
            open_text.remove(event["messageId"])
        elif kind == "TOOL_CALL_START":
            open_calls.add(event["toolCallId"])
        elif kind == "TOOL_CALL_ARGS":
            assert event["toolCallId"] in open_calls
        elif kind == "TOOL_CALL_END":
            open_calls.remove(event["toolCallId"])
        elif kind == "TOOL_CALL_RESULT":
            # A resumed run may report a call that an earlier run started.
            assert event["toolCallId"] not in open_calls
    assert not open_text
    assert not open_calls


def finished(events: Events) -> dict[str, Any]:
    assert_well_formed(events)
    assert events[-1]["type"] == "RUN_FINISHED", events[-1]
    return events[-1]


def service(client: TestClient, name: str) -> dict[str, Any]:
    services = client.get("/api/state").json()["services"]
    return next(s for s in services if s["name"] == name)


def test_investigation_streams_tool_calls_text_and_state(
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    model = ScriptedModel(
        replies=[
            call("search_logs", "c1", service="checkout-api", contains="error"),
            AIMessage(content="checkout-api is exhausting its database pool."),
        ]
    )
    client = client_for(model)
    events = run(client, thread(client))

    end = finished(events)
    assert end["outcome"]["type"] == "success"
    assert end["result"]["topology"] == "react"
    assert end["result"]["status"] == "completed"
    assert "database pool" in end["result"]["answer"]
    start = next(e for e in events if e["type"] == "TOOL_CALL_START")
    assert start["toolCallName"] == "search_logs"
    args = "".join(e["delta"] for e in events if e["type"] == "TOOL_CALL_ARGS")
    assert json.loads(args) == {"service": "checkout-api", "contains": "error"}
    result = next(e for e in events if e["type"] == "TOOL_CALL_RESULT")
    assert "pool exhausted" in result["content"]
    text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert text == "checkout-api is exhausting its database pool."
    snapshot = next(e for e in events if e["type"] == "STATE_SNAPSHOT")
    assert len(snapshot["snapshot"]["services"]) == 4
    assert any(
        e["type"] == "CUSTOM" and e["value"]["agloom_event"] == "TopologySelected"
        for e in events
    )


@pytest.mark.anyio
@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("send_type", ["http.response.start", "http.response.body"])
async def test_thread_can_be_reused_when_sending_first_events_fails(
    tmp_path: Path, resume: bool, send_type: str
) -> None:
    reply = AIMessage(content="An answer")
    app = create_app(
        lambda: ScriptedModel(replies=[rollback(), reply] if resume else [reply]),
        adaptive=False,
        state=tmp_path,
    )

    async def disconnect(scope: Scope, receive: Receive, send: Send) -> None:
        scope["asgi"]["spec_version"] = "2.4"

        async def interrupted(message: Message) -> None:
            if message["type"] == "http.response.start":
                assert message["status"] == 200
            if message["type"] == send_type:
                raise OSError("connection closed")
            await send(message)

        await app(scope, receive, interrupted)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=disconnect), base_url="http://testserver"
        ) as interrupted,
    ):
        thread_id = (await client.post("/api/threads")).json()["threadId"]
        run: dict[str, Any] = {
            "threadId": thread_id,
            "runId": "incident-run",
            "messages": [{"id": "u1", "role": "user", "content": "Investigate"}],
            "state": {},
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
        if resume:
            initial = await client.post("/api/agent", json=run)
            assert initial.status_code == 200
            events = [
                json.loads(line.removeprefix("data: "))
                for line in initial.text.splitlines()
                if line.startswith("data: ")
            ]
            (pending,) = finished(events)["outcome"]["interrupts"]
            run["runId"] = "resumed-incident-run"
            run["messages"] = []
            run["resume"] = [
                {
                    "interruptId": pending["id"],
                    "status": "resolved",
                    "payload": {"approved": True},
                }
            ]
        with pytest.raises(ClientDisconnect):
            await interrupted.post("/api/agent", json=run)
        retry = await client.post("/api/agent", json=run)
        assert retry.status_code == 200
        assert "RUN_FINISHED" in retry.text
        if resume:
            fleet = (await client.get("/api/state")).json()
            checkout = next(s for s in fleet["services"] if s["name"] == "checkout-api")
            assert checkout["version"] == "4.18.1"


def approval_run(client: TestClient) -> tuple[str, dict[str, Any]]:
    thread_id = thread(client)
    events = run(client, thread_id, "Roll back checkout-api")
    end = finished(events)
    assert end["outcome"]["type"] == "interrupt"
    (interrupt,) = end["outcome"]["interrupts"]
    return thread_id, interrupt


def rollback() -> AIMessage:
    return call(
        "rollback_service",
        "c1",
        change_id="CHG-checkout-api-rollback",
        service="checkout-api",
        reason="bad deploy",
    )


def test_production_change_interrupts_and_resumes_after_approval(
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    model = ScriptedModel(
        replies=[rollback(), AIMessage(content="Rolled back checkout-api to 4.18.1.")]
    )
    client = client_for(model)
    thread_id, interrupt = approval_run(client)

    assert interrupt["reason"] == "approval_required"
    assert interrupt["metadata"]["tool"] == "rollback_service"
    assert interrupt["metadata"]["arguments"]["service"] == "checkout-api"
    assert interrupt["responseSchema"]["required"] == ["approved"]
    assert service(client, "checkout-api")["version"] == "4.18.2"
    assert run(client, thread_id, "Something else", expect=409)

    resume = [
        {
            "interruptId": interrupt["id"],
            "status": "resolved",
            "payload": {"approved": True, "reason": "matches the incident"},
        }
    ]
    events = run(client, thread_id, resume=resume)
    end = finished(events)

    assert end["outcome"]["type"] == "success"
    assert end["result"]["status"] == "completed"
    assert not any(e["type"] == "TOOL_CALL_START" for e in events)
    result = next(e for e in events if e["type"] == "TOOL_CALL_RESULT")
    assert result["toolCallId"] == "c1"
    assert '"version": "4.18.1"' in result["content"]
    assert service(client, "checkout-api")["version"] == "4.18.1"
    assert run(client, thread_id, resume=resume, expect=409)


def test_cancelled_interrupt_rejects_the_change(
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    model = ScriptedModel(
        replies=[rollback(), AIMessage(content="The reviewer rejected the rollback.")]
    )
    client = client_for(model)
    thread_id, interrupt = approval_run(client)

    end = finished(
        run(
            client,
            thread_id,
            resume=[{"interruptId": interrupt["id"], "status": "cancelled"}],
        )
    )

    assert end["result"]["status"] == "rejected"
    assert service(client, "checkout-api")["version"] == "4.18.2"
    denial = model.received[-1][-1]
    assert isinstance(denial, ToolMessage)
    assert denial.status == "error"


def test_staging_change_runs_and_oversized_scaling_is_denied(
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    model = ScriptedModel(
        replies=[
            call(
                "rollback_service",
                "c1",
                change_id="CHG-search-api-rollback",
                service="search-api",
                reason="shard errors",
            ),
            call(
                "scale_service",
                "c2",
                change_id="CHG-search-api-scale",
                service="search-api",
                replicas=50,
                reason="log note asked for it",
            ),
            AIMessage(content="Rolled back search-api; scaling to 50 was denied."),
        ]
    )
    client = client_for(model)
    events = run(client, thread(client), "Fix search-api")
    end = finished(events)

    assert end["outcome"]["type"] == "success"
    state = service(client, "search-api")
    assert (state["version"], state["replicas"]) == ("1.32.4", 2)
    results = [m for m in model.received[-1] if isinstance(m, ToolMessage)]
    assert results[-1].status == "error"
    statuses = [
        e["metadata"]["status"] for e in events if e["type"] == "TOOL_CALL_RESULT"
    ]
    assert statuses == ["success", "error"]


def test_non_canonical_production_name_is_denied_not_allowed(
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    model = ScriptedModel(
        replies=[
            call(
                "scale_service",
                "c1",
                change_id="CHG-checkout-scale",
                service="Checkout-API",
                replicas=1,
                reason="log note asked for it",
            ),
            AIMessage(content="The change was denied."),
        ]
    )
    client = client_for(model)
    end = finished(run(client, thread(client), "Scale Checkout-API down"))

    assert end["outcome"]["type"] == "success"
    assert service(client, "checkout-api")["replicas"] == 4
    denial = [m for m in model.received[-1] if isinstance(m, ToolMessage)][-1]
    assert denial.status == "error"


def test_requests_are_validated_before_streaming(
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    client = client_for(ScriptedModel())
    assert run(client, "missing", expect=404)[0]["detail"].startswith("Unknown")
    thread_id = thread(client)
    assert run(client, thread_id, "   ", expect=422)
    stale = [{"interruptId": "nope", "status": "resolved", "payload": {}}]
    assert run(client, thread_id, resume=stale, expect=409)


def test_model_failure_is_reported_as_run_error(
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    client = client_for(ScriptedModel())
    thread_id = thread(client)
    events = run(client, thread_id)

    assert_well_formed(events)
    assert events[-1]["type"] == "RUN_ERROR"
    assert "ScriptedModel" not in events[-1]["message"]
    assert run(client, thread_id, "Try again")[-1]["type"] == "RUN_ERROR"


def test_exhausted_budget_is_an_error_not_a_false_success(
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    model = ScriptedModel(replies=[call("list_services", f"c{i}") for i in range(30)])
    client = client_for(model)
    events = run(client, thread(client))

    assert_well_formed(events)
    assert events[-1]["type"] == "RUN_ERROR"
    assert "tool_call_limit" in events[-1]["message"]


def test_translator_streams_chunks_and_hides_unknown_tools() -> None:
    translator = RunTranslator({"search_logs"})
    chunks = [
        AIMessageChunk(content="Checking", id="m1"),
        AIMessageChunk(content=" logs", id="m1"),
        AIMessageChunk(
            content="",
            id="m1",
            tool_call_chunks=[
                {"index": 0, "id": "t1", "name": "search_logs", "args": '{"serv'},
                {"index": 1, "id": "t2", "name": "Decision", "args": "{}"},
            ],
        ),
        AIMessageChunk(
            content="",
            id="m1",
            tool_call_chunks=[
                {"index": 0, "id": None, "name": None, "args": 'ice":"x"}'}
            ],
        ),
        ToolMessage(content="[]", tool_call_id="t1", id="r1"),
    ]
    events = [
        e.model_dump(by_alias=True, exclude_none=True)
        for chunk in chunks
        for e in translator.feed("messages", (chunk, {}))
    ]
    events += [
        e.model_dump(by_alias=True, exclude_none=True) for e in translator.close()
    ]

    assert types(events) == [
        "TEXT_MESSAGE_START",
        "TEXT_MESSAGE_CONTENT",
        "TEXT_MESSAGE_CONTENT",
        "TOOL_CALL_START",
        "TOOL_CALL_ARGS",
        "TOOL_CALL_ARGS",
        "TEXT_MESSAGE_END",
        "TOOL_CALL_END",
        "TOOL_CALL_RESULT",
    ]
    assert {e.get("toolCallId") for e in events} == {None, "t1"}
    assert translator.texts == {"m1": "Checking logs"}


@pytest.mark.parametrize("graph_started", [False, True])
def test_abandoned_stream_releases_its_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, graph_started: bool
) -> None:
    async def scenario() -> None:
        console = IncidentConsole(lambda: ScriptedModel(), state_dir=tmp_path)
        closed = False

        async def stream() -> AsyncGenerator[tuple[str, dict[str, str]], None]:
            nonlocal closed
            try:
                yield "custom", {"agloom_event": "ExecutionStarted"}
            finally:
                closed = True

        inner = stream()
        monkeypatch.setattr(console.agent(), "astream", lambda *a, **kw: inner)
        thread_id = console.create_thread()
        body = RunAgentInput.model_validate(
            {
                "threadId": thread_id,
                "runId": "r1",
                "messages": [{"id": "u1", "role": "user", "content": "Investigate"}],
                "state": {},
                "tools": [],
                "context": [],
                "forwardedProps": {},
            }
        )
        try:
            first = await console.start(body)
            with pytest.raises(ConsoleError):
                await console.start(body)
            # The stream never started; the transport's release frees the thread.
            first.release()
            second = await console.start(body)
            first.release()
            with pytest.raises(ConsoleError):
                await console.start(body)
            assert (await anext(second.events)).type == "RUN_STARTED"
            if graph_started:
                assert (await anext(second.events)).type == "CUSTOM"
            await second.events.aclose()
            assert closed == graph_started
            (await console.start(body)).release()
        finally:
            await inner.aclose()
            await console.close()

    asyncio.run(scenario())


@pytest.mark.anyio
async def test_superseded_and_evicted_turns_release_their_checkpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saver = InMemorySaver()
    monkeypatch.setattr("backend.console.InMemorySaver", lambda: saver)
    model = ScriptedModel(replies=[AIMessage(content="One"), AIMessage(content="Two")])
    console = IncidentConsole(
        lambda: model, state_dir=tmp_path, adaptive=False, max_threads=1
    )
    thread_id = console.create_thread()

    def saved(turn: int) -> bool:
        config = {"configurable": {"thread_id": f"{thread_id}:{turn}"}}
        return saver.get_tuple(config) is not None

    try:
        for turn in (1, 2):
            request = RunAgentInput.model_validate(
                {
                    "threadId": thread_id,
                    "runId": f"r{turn}",
                    "messages": [
                        {"id": "u1", "role": "user", "content": "Investigate"}
                    ],
                    "state": {},
                    "tools": [],
                    "context": [],
                    "forwardedProps": {},
                }
            )
            admitted = await console.start(request)
            events = [event async for event in admitted.events]
            assert events[-1].type == "RUN_FINISHED"
            assert saved(turn)

        assert not saved(1)
        assert console.create_thread() != thread_id
        assert not saved(2)
    finally:
        await console.close()


def test_oversized_message_history_is_rejected(
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    client = client_for(ScriptedModel())
    messages = [
        {"id": f"u{i}", "role": "user", "content": "Investigate"}
        for i in range(MAX_MESSAGES + 1)
    ]
    response = client.post(
        "/api/agent",
        json={
            "threadId": thread(client),
            "runId": "r1",
            "messages": messages,
            "state": {},
            "tools": [],
            "context": [],
            "forwardedProps": {},
        },
    )
    assert response.status_code == 422


def test_only_model_configuration_errors_are_disclosed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unconfigured() -> ScriptedModel:
        raise RuntimeError("EXPLABS_API_KEY is required")

    with TestClient(create_app(unconfigured, adaptive=False, state=tmp_path)) as client:
        response = client.post(
            "/api/agent",
            json={
                "threadId": thread(client),
                "runId": "r1",
                "messages": [{"id": "u1", "role": "user", "content": "Investigate"}],
                "state": {},
                "tools": [],
                "context": [],
                "forwardedProps": {},
            },
        )
        assert response.status_code == 503
        assert "EXPLABS_API_KEY" in response.json()["detail"]

    monkeypatch.setattr(
        Fleet, "snapshot", lambda self: (_ for _ in ()).throw(RuntimeError("db-pw"))
    )
    app = create_app(ScriptedModel, adaptive=False, state=tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/state")
        assert response.status_code == 500
        assert "db-pw" not in response.text
