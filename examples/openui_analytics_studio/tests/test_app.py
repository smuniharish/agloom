from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Callable
from typing import Any

import httpx
import pytest
from backend.analytics import PRODUCTS, REGIONS, kpis, make_tools, revenue_by
from backend.app import create_app
from backend.studio import (
    OPENUI_PROMPT,
    SYSTEM_PROMPT,
    AnalyticsStudio,
    StudioError,
)
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from pydantic import ValidationError
from starlette.requests import ClientDisconnect
from starlette.types import Message, Receive, Scope, Send

from tests.conftest import ScriptedModel, call

ANSWER = """root = Card([title, chart, followUps])
title = TextContent("EMEA revenue: $1.2M", "large-heavy")
chart = BarChart(["Atlas"], [Series("Revenue", [1200])])
followUps = FollowUpBlock([FollowUpItem("Compare with APAC")])"""


def thread(client: TestClient) -> str:
    response = client.post("/api/threads")
    assert response.status_code == 201
    return response.json()["threadId"]


def turn(
    client: TestClient, thread_id: str, content: str, **extra: Any
) -> list[dict[str, Any]]:
    with client.stream(
        "POST", f"/api/threads/{thread_id}/turns", json={"content": content, **extra}
    ) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        return [
            json.loads(line.removeprefix("data: "))
            for line in response.iter_lines()
            if line.startswith("data: ")
        ]


def test_breakdowns_reconcile_with_kpis() -> None:
    total = kpis()["revenue"]
    for dimension in ("region", "product", "month"):
        assert sum(r["revenue"] for r in revenue_by(dimension)) == total
    assert sum(kpis(region)["revenue"] for region in REGIONS) == total
    assert [r["product"] for r in revenue_by("product", region="EMEA")] == list(
        PRODUCTS
    )


def test_tools_validate_their_arguments() -> None:
    tools = {t.name: t for t in make_tools()}
    assert len(tools["top_customers"].invoke({"limit": 3, "region": "APAC"})) == 2
    with pytest.raises(ValidationError):
        tools["top_customers"].invoke({"limit": 50})
    with pytest.raises(ValidationError):
        tools["sales_kpis"].invoke({"region": "Mars"})


def test_system_prompt_is_the_generated_openui_prompt() -> None:
    assert SYSTEM_PROMPT.endswith(OPENUI_PROMPT)
    assert "openui-lang" in OPENUI_PROMPT
    assert "root = Card(" in OPENUI_PROMPT
    assert (
        "Query(" not in OPENUI_PROMPT
    )  # data comes from Agloom tools, not the browser


def test_turn_streams_tools_and_an_openui_answer_then_keeps_history(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    model = scripted(
        call("sales_kpis", "c1", region="EMEA"),
        AIMessage(content=ANSWER),
        AIMessage(content=ANSWER),
    )
    client = client_for(model)
    thread_id = thread(client)

    events = turn(client, thread_id, "How is EMEA doing?")
    types = [e["type"] for e in events]
    assert types[0] == "run_started"
    assert types[-1] == "run_finished"
    assert {"type": "topology", "topology": "react"} in events
    started = next(e for e in events if e["type"] == "tool_started")
    assert started["name"] == "sales_kpis"
    assert any(e["type"] == "tool_finished" and e["id"] == "c1" for e in events)
    assert events[-1]["answer"] == ANSWER
    assert events[-1]["toolCalls"] == 1
    tool_output = model.received[1][-1]
    assert json.loads(tool_output.text)["scope"] == "EMEA"
    assert model.received[0][0].text == SYSTEM_PROMPT

    events = turn(
        client,
        thread_id,
        "Compare with APAC",
        context={"compare": {"region": {"value": "APAC"}}},
    )
    assert events[-1]["type"] == "run_finished"
    task = model.received[-1][-1].text
    assert "Earlier conversation" in task
    assert ANSWER in task
    assert "Current request:\nCompare with APAC" in task
    assert '"APAC"' in task

    history = client.get(f"/api/threads/{thread_id}").json()["messages"]
    assert [m["role"] for m in history] == ["user", "assistant"] * 2
    assert history[1]["content"] == ANSWER


def test_failed_turn_reports_an_error_and_is_not_stored(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    client = client_for(scripted())
    thread_id = thread(client)

    events = turn(client, thread_id, "Revenue by month")

    assert events[-1]["type"] == "run_error"
    assert "execution_failed" in events[-1]["message"]
    assert client.get(f"/api/threads/{thread_id}").json()["messages"] == []


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"content": "   "}, 422),
        ({"content": "x" * 2_001}, 422),
        ({"content": "ok", "context": {"blob": "x" * 2_100}}, 422),
    ],
)
def test_invalid_turns_are_rejected_before_streaming(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
    body: dict[str, Any],
    status: int,
) -> None:
    client = client_for(scripted())
    response = client.post(f"/api/threads/{thread(client)}/turns", json=body)
    assert response.status_code == status


def test_unknown_threads_are_not_found(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    client = client_for(scripted())
    assert client.get("/api/threads/nope").status_code == 404
    assert (
        client.post("/api/threads/nope/turns", json={"content": "hi"}).status_code
        == 404
    )


@pytest.mark.anyio
async def test_thread_can_be_reused_after_the_transport_disconnects(
    scripted: Callable[..., ScriptedModel],
) -> None:
    app = create_app(lambda: scripted(AIMessage(content=ANSWER)))

    async def disconnect(scope: Scope, receive: Receive, send: Send) -> None:
        scope["asgi"]["spec_version"] = "2.4"

        async def interrupted(message: Message) -> None:
            if message["type"] == "http.response.body":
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
        path = f"/api/threads/{thread_id}/turns"
        body = {"content": "Compare sales"}
        with pytest.raises(ClientDisconnect):
            await interrupted.post(path, json=body)
        retry = await client.post(path, json=body)
        assert retry.status_code == 200
        assert '"run_finished"' in retry.text


def test_rejected_context_does_not_leave_the_thread_busy(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    client = client_for(scripted(AIMessage(content=ANSWER)))
    thread_id = thread(client)
    oversized = {"content": "hi", "context": {"note": "x" * 3_000}}
    response = client.post(f"/api/threads/{thread_id}/turns", json=oversized)
    assert response.status_code == 422
    assert turn(client, thread_id, "Revenue by region")[-1]["type"] == "run_finished"


@pytest.mark.anyio
@pytest.mark.parametrize("graph_started", [False, True])
async def test_abandoned_stream_releases_its_thread(
    scripted: Callable[..., ScriptedModel],
    monkeypatch: pytest.MonkeyPatch,
    graph_started: bool,
) -> None:
    studio = AnalyticsStudio(scripted)
    closed = False

    async def stream() -> AsyncGenerator[tuple[str, dict[str, str]], None]:
        nonlocal closed
        try:
            yield "custom", {"agloom_event": "TopologySelected", "topology": "react"}
        finally:
            closed = True

    inner = stream()
    monkeypatch.setattr(studio.agent(), "astream", lambda *a, **kw: inner)
    thread_id = studio.create_thread()
    first = studio.start(thread_id, "Revenue by region")
    with pytest.raises(StudioError):
        studio.start(thread_id, "Revenue by region")
    # The stream never started; the transport's release frees the thread.
    first.release()
    second = studio.start(thread_id, "Revenue by region")
    first.release()
    with pytest.raises(StudioError):
        studio.start(thread_id, "Revenue by region")
    assert (await anext(second.events))["type"] == "run_started"
    try:
        if graph_started:
            assert (await anext(second.events))["type"] == "topology"
        await second.events.aclose()
        assert closed == graph_started
        studio.start(thread_id, "Revenue by region").release()
    finally:
        await inner.aclose()
        await studio.close()


def test_stored_history_is_bounded(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.studio.MAX_STORED_MESSAGES", 4)
    client = client_for(scripted(*(AIMessage(content=ANSWER) for _ in range(3))))
    thread_id = thread(client)
    for question in ("first", "second", "third"):
        assert turn(client, thread_id, question)[-1]["type"] == "run_finished"
    messages = client.get(f"/api/threads/{thread_id}").json()["messages"]
    assert [m["content"] for m in messages if m["role"] == "user"] == [
        "second",
        "third",
    ]


def test_only_model_configuration_errors_are_disclosed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unconfigured() -> ScriptedModel:
        raise RuntimeError("EXPLABS_API_KEY is required")

    with TestClient(create_app(unconfigured)) as client:
        response = client.post(
            f"/api/threads/{thread(client)}/turns", json={"content": "hi"}
        )
        assert response.status_code == 503
        assert "EXPLABS_API_KEY" in response.json()["detail"]

    def broken(self: AnalyticsStudio, thread_id: str) -> list[dict[str, str]]:
        raise RuntimeError("db-pw")

    monkeypatch.setattr(AnalyticsStudio, "history", broken)
    with TestClient(create_app(ScriptedModel), raise_server_exceptions=False) as client:
        response = client.get(f"/api/threads/{thread(client)}")
        assert response.status_code == 500
        assert "db-pw" not in response.text
