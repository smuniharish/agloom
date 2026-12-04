"""HTTP contract: sessions, the SSE stream of A2UI messages, and renderer actions."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from backend.app import create_app
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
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


def action(name: str, surface: str, **context: object) -> dict[str, object]:
    return {
        "version": "1.0",
        "action": {
            "name": name,
            "surfaceId": surface,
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


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        (action("submit_request", "missing", request="x"), 404),
        (action("submit_request", "desk", request=""), 422),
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
