"""HTTP contract: sessions, the SSE stream of A2UI messages, and renderer actions."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from backend.a2ui import SurfaceHub
from backend.app import create_app
from backend.desk import SupportDesk
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from starlette.requests import ClientDisconnect
from starlette.types import Message, Scope
from tests.conftest import ScriptedModel


@pytest.fixture
def client(
    tmp_path: Path, scripted: Callable[..., ScriptedModel]
) -> Iterator[TestClient]:
    model = scripted(AIMessage(content="Order A-1001 was delivered."))
    with TestClient(
        create_app(lambda: model, adaptive=False, state=tmp_path)
    ) as client:
        yield client


def action(name: str, surface_id: str, **context: object) -> dict[str, object]:
    return {
        "version": "1.0",
        "action": {
            "name": name,
            "surfaceId": surface_id,
            "sourceComponentId": "submit",
            "timestamp": "2026-01-01T00:00:00Z",
            "context": context,
        },
    }


def test_health_reports_catalog(client: TestClient) -> None:
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["catalog"].endswith("/basic/catalog.json")


def test_event_stream_starts_with_surface_snapshot(client: TestClient) -> None:
    session = client.post("/api/sessions").json()["session_id"]
    messages = []
    with client.stream("GET", f"/api/sessions/{session}/events") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line.startswith("data: "):
                messages.append(json.loads(line[6:]))
            if len(messages) == 2:
                break
    assert [m["createSurface"]["surfaceId"] for m in messages] == ["desk", "orders"]
    assert all(m["version"] == "1.0" for m in messages)


@pytest.mark.anyio
@pytest.mark.parametrize("asgi_spec", ["2.3", "2.4"])
async def test_event_stream_capacity_is_released_after_disconnect(
    tmp_path: Path,
    scripted: Callable[..., ScriptedModel],
    monkeypatch: pytest.MonkeyPatch,
    asgi_spec: str,
) -> None:
    monkeypatch.setattr("backend.a2ui.MAX_EVENT_STREAMS", 1)
    app = create_app(scripted, state=tmp_path)

    @asynccontextmanager
    async def connect(path: str) -> AsyncIterator[tuple[int, asyncio.Event]]:
        scope: Scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": asgi_spec},
            "method": "GET",
            "scheme": "http",
            "path": path,
            "query_string": b"",
            "headers": [],
        }
        disconnect = asyncio.Event()
        body_started = asyncio.Event()
        response = asyncio.get_running_loop().create_future()

        async def receive() -> Message:
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message: Message) -> None:
            if message["type"] == "http.response.start":
                response.set_result(message["status"])
            elif message.get("more_body"):
                body_started.set()
                if asgi_spec == "2.4":
                    await disconnect.wait()
                    raise OSError("connection closed")
                await asyncio.Future()

        task = asyncio.create_task(app(scope, receive, send))
        try:
            yield await response, body_started
        finally:
            disconnect.set()
            if asgi_spec == "2.4" and body_started.is_set():
                with pytest.raises(ClientDisconnect):
                    await task
            else:
                await task

    async with (
        asyncio.timeout(5),
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        session = (await client.post("/api/sessions")).json()["session_id"]
        path = f"/api/sessions/{session}/events"
        async with connect(path) as (status, streaming):
            assert status == 200
            await streaming.wait()
            async with connect(path) as (status, _):
                assert status == 429
        async with connect(path) as (status, streaming):
            assert status == 200
            await streaming.wait()


def test_actions_drive_the_agent(client: TestClient) -> None:
    session = client.post("/api/sessions").json()["session_id"]
    response = client.post(
        f"/api/sessions/{session}/actions",
        json=action("submit_request", "desk", request="Where is A-1001?"),
    )
    assert response.status_code == 202
    conflict = client.post(
        f"/api/sessions/{session}/actions",
        json=action("cancel_run", "orders"),
    )
    assert conflict.status_code in (202, 409)


@pytest.mark.anyio
@pytest.mark.parametrize("streamed", [False, True])
async def test_json_requests_enforce_the_body_limit(
    tmp_path: Path, scripted: Callable[..., ScriptedModel], streamed: bool
) -> None:
    app = create_app(scripted, state=tmp_path)
    payload = json.dumps(
        action("use_example", "desk", prompt="Look up an order")
    ).encode()
    at_limit = payload.ljust(64 * 1024)

    async def chunks(body: bytes) -> AsyncIterator[bytes]:
        yield body[:1024]
        yield body[1024:]

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        session = (await client.post("/api/sessions")).json()["session_id"]

        async def submit(body: bytes) -> httpx.Response:
            return await client.post(
                f"/api/sessions/{session}/actions",
                headers={"Content-Type": "application/json"},
                content=chunks(body) if streamed else body,
            )

        assert (await submit(at_limit)).status_code == 202
        response = await submit(at_limit + b" ")
        assert response.status_code == 413
        assert response.json()["detail"] == "Request body exceeds 64 KiB"


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        (action("submit_request", "missing", request="x"), 404),
        (action("submit_request", "desk", request=""), 422),
        (action("submit_request", "desk", request="x", surface="orders"), 422),
        (action("explode", "desk"), 400),
        ({"version": "0.9", "action": {"name": "x", "surfaceId": "desk"}}, 422),
    ],
)
def test_invalid_actions(
    client: TestClient, payload: dict[str, object], status: int
) -> None:
    session = client.post("/api/sessions").json()["session_id"]
    response = client.post(f"/api/sessions/{session}/actions", json=payload)
    assert response.status_code == status, response.text


def test_unknown_session_is_404(client: TestClient) -> None:
    assert client.get("/api/sessions/nope").status_code == 404
    assert client.get("/api/sessions/nope/events").status_code == 404
    response = client.post("/api/sessions/nope/actions", json=action("x", "desk"))
    assert response.status_code == 404


def test_session_eviction_closes_the_hub_on_its_event_loop(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    evict = SupportDesk._evict
    close = SurfaceHub.close

    def evict_at_capacity(desk: SupportDesk) -> None:
        desk._max_sessions = 1
        evict(desk)

    def close_on_loop(hub: SurfaceHub) -> None:
        asyncio.get_running_loop()
        close(hub)

    with monkeypatch.context() as patches:
        patches.setattr(SupportDesk, "_evict", evict_at_capacity)
        patches.setattr(SurfaceHub, "close", close_on_loop)
        first = client.post("/api/sessions").json()["session_id"]
        assert client.post("/api/sessions").status_code == 201
        assert client.get(f"/api/sessions/{first}/events").status_code == 404
