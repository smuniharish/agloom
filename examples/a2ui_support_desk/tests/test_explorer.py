"""Topology explorer: catalogue, validation, and real Agloom execution."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncGenerator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest
from backend.app import create_app
from backend.explorer import (
    ExplorerError,
    ExplorerRequest,
    ExplorerRun,
    TopologyExplorer,
    catalogue,
)
from backend.orders import OrderBook
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import PrivateAttr
from starlette.requests import ClientDisconnect
from starlette.types import Message, Receive, Scope, Send
from tests.conftest import ScriptedModel, call

from agloom import Agent, TopologyName


def make_client(tmp_path: Path, model: ScriptedModel) -> TestClient:
    return TestClient(create_app(lambda: model, adaptive=False, state=tmp_path))


@pytest.fixture
def client(
    tmp_path: Path, scripted: Callable[..., ScriptedModel]
) -> Iterator[TestClient]:
    with make_client(tmp_path, scripted()) as client:
        yield client


def run(client: TestClient, **body: Any) -> list[dict[str, Any]]:
    with client.stream("POST", "/api/explorer/runs", json=body) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("application/x-ndjson")
        return [json.loads(line) for line in response.iter_lines() if line]


def test_catalogue_describes_every_agloom_topology(client: TestClient) -> None:
    body = client.get("/api/topologies").json()
    assert [t["id"] for t in body["topologies"]] == [t.value for t in TopologyName]
    assert body["default_mode"] == "auto"
    assert all(t["example"] and t["flow"] for t in body["topologies"])


@pytest.mark.parametrize("info", catalogue()["topologies"], ids=lambda i: i["id"])
def test_worker_requirement_matches_agloom_validation(
    info: dict[str, Any], scripted: Callable[..., ScriptedModel]
) -> None:
    explorer = TopologyExplorer(scripted, OrderBook())
    request = ExplorerRequest(
        task="x",
        mode="explicit",
        topology=info["id"],
        composition=("react", "supervisor") if info["id"] == "hybrid" else (),
        use_workers=False,
    )
    needs_workers = info["requires_workers"] or info["id"] == "hybrid"
    if needs_workers:
        with pytest.raises(ExplorerError, match="requires workers"):
            explorer.prepare(request)
    else:
        explorer.prepare(request).close()
    explorer.prepare(request.model_copy(update={"use_workers": True})).close()


def test_explicit_react_runs_tools_and_reports_selection(
    tmp_path: Path, scripted: Callable[..., ScriptedModel]
) -> None:
    model = scripted(
        call("lookup_order", "c1", order_id="A-1002"),
        AIMessage(content="A-1002 has **$249.00** refundable."),
    )
    with make_client(tmp_path, model) as client:
        records = run(
            client, task="Balance of A-1002?", mode="explicit", topology="react"
        )
    labels = [r["label"] for r in records if r["type"] == "progress"]
    assert "Selected react" in labels
    assert "Tool lookup_order returned" in labels
    result = records[-1]
    assert result["type"] == "result"
    assert result["selected"] == {
        "mode": "topology",
        "topology": "react",
        "reason": result["selected"]["reason"],
        "nested": [],
    }
    assert result["requested"]["mode"] == "explicit"
    assert result["tool_calls"] == 1
    assert "$249.00" in result["answer"]


def test_explicit_pipeline_runs_its_default_stages(
    tmp_path: Path, scripted: Callable[..., ScriptedModel]
) -> None:
    model = scripted(
        AIMessage(content="Facts."),
        AIMessage(content="Draft."),
        AIMessage(content="Final reply."),
    )
    with make_client(tmp_path, model) as client:
        records = run(
            client, task="Summarise A-1003", mode="explicit", topology="pipeline"
        )
    assert records[-1]["selected"]["topology"] == "pipeline"
    assert records[-1]["answer"] == "Final reply."
    assert len(model.received) == 3


def test_failed_run_reports_an_error_record(client: TestClient) -> None:
    records = run(client, task="Anything", mode="explicit", topology="react")
    assert records[-1]["type"] == "error"
    assert records[-1]["selected"]["topology"] == "react"


class BrokenAgent:
    def astream(self, *args: Any, **kwargs: Any) -> Any:
        raise OSError("connect to http://10.0.0.7:4000 failed for key sk-secret")

    def close(self) -> None:
        pass


def test_run_failure_does_not_disclose_internal_error_text(
    scripted: Callable[..., ScriptedModel],
) -> None:
    explorer = TopologyExplorer(scripted, OrderBook())
    request = ExplorerRequest(task="Anything", mode="explicit", topology="react")
    admitted = ExplorerRun(BrokenAgent(), lambda: None)  # type: ignore[arg-type]

    async def collect() -> list[dict[str, Any]]:
        return [record async for record in explorer.run(request, admitted)]

    record = asyncio.run(collect())[-1]
    assert record["type"] == "error"
    assert "sk-secret" not in record["message"]
    assert "10.0.0.7" not in record["message"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {"mode": "explicit", "topology": "supervisor", "use_workers": False},
            "requires workers",
        ),
        (
            {"mode": "explicit", "topology": "hybrid"},
            "requires an explicit composition",
        ),
        (
            {
                "mode": "explicit",
                "topology": "hybrid",
                "composition": ["hybrid", "react"],
            },
            "composition",
        ),
        ({"mode": "explicit"}, "requires a topology"),
        ({"mode": "auto", "topology": "react"}, "chooses the topology itself"),
        (
            {"mode": "explicit", "topology": "react", "candidates": ["react"]},
            "automatic",
        ),
        ({"mode": "warp"}, "auto"),
    ],
)
def test_unsupported_combinations_are_rejected(
    client: TestClient, body: dict[str, Any], message: str
) -> None:
    response = client.post("/api/explorer/runs", json={"task": "Hello", **body})
    assert response.status_code == 422
    assert message in json.dumps(response.json())


def test_busy_explorer_refuses_new_runs(scripted: Callable[..., ScriptedModel]) -> None:
    explorer = TopologyExplorer(scripted, OrderBook(), max_concurrent=0)
    with pytest.raises(ExplorerError) as raised:
        explorer.prepare(ExplorerRequest(task="x", mode="explicit", topology="react"))
    assert raised.value.status == 429


@pytest.mark.anyio
@pytest.mark.parametrize("disconnect_at", ["http.response.start", "http.response.body"])
async def test_explorer_admission_is_released_when_the_transport_disconnects(
    tmp_path: Path,
    scripted: Callable[..., ScriptedModel],
    monkeypatch: pytest.MonkeyPatch,
    disconnect_at: str,
) -> None:
    model = scripted(AIMessage(content="An answer"))
    explorer = TopologyExplorer(lambda: model, OrderBook(), max_concurrent=1)
    monkeypatch.setattr("backend.app.TopologyExplorer", lambda *_: explorer)
    app = create_app(lambda: model, state=tmp_path)

    async def disconnect(scope: Scope, receive: Receive, send: Send) -> None:
        scope["asgi"]["spec_version"] = "2.4"

        async def interrupted(message: Message) -> None:
            if message["type"] == disconnect_at:
                raise OSError("connection closed")
            await send(message)

        await app(scope, receive, interrupted)

    body = {"task": "Anything", "mode": "explicit", "topology": "react"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=disconnect), base_url="http://testserver"
        ) as client,
    ):
        with pytest.raises(ClientDisconnect):
            await client.post("/api/explorer/runs", json=body)
        assert explorer.active == 0
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as retry:
            assert (
                await retry.post("/api/explorer/runs", json=body)
            ).status_code == 200


@pytest.mark.anyio
async def test_write_failure_closes_the_agent_stream_before_releasing_the_slot(
    tmp_path: Path,
    scripted: Callable[..., ScriptedModel],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    explorer = TopologyExplorer(scripted, OrderBook(), max_concurrent=1)
    monkeypatch.setattr("backend.app.TopologyExplorer", lambda *_: explorer)
    app = create_app(scripted, state=tmp_path)
    active_on_cleanup: list[int] = []

    async def stream() -> AsyncGenerator[tuple[str, tuple[ToolMessage, object]], None]:
        try:
            tool = ToolMessage(
                content="An order", name="lookup_order", tool_call_id="c1"
            )
            yield "messages", (tool, {})
        finally:
            active_on_cleanup.append(explorer.active)

    inner = stream()
    monkeypatch.setattr(Agent, "astream", lambda *a, **kw: inner)

    async def disconnect(scope: Scope, receive: Receive, send: Send) -> None:
        scope["asgi"]["spec_version"] = "2.4"

        async def interrupted(message: Message) -> None:
            if message["type"] == "http.response.body" and message["body"]:
                record = json.loads(message["body"])
                if record["label"] == "Tool lookup_order returned":
                    raise OSError("connection closed")
            await send(message)

        await app(scope, receive, interrupted)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=disconnect), base_url="http://testserver"
        ) as client,
    ):
        try:
            with pytest.raises(ClientDisconnect):
                await client.post(
                    "/api/explorer/runs",
                    json={"task": "x", "mode": "explicit", "topology": "react"},
                )
            assert active_on_cleanup == [1]
            assert explorer.active == 0
        finally:
            await inner.aclose()


class HangingModel(ScriptedModel):
    _started: asyncio.Event = PrivateAttr(default_factory=asyncio.Event)
    _cleaned: asyncio.Event = PrivateAttr(default_factory=asyncio.Event)

    async def _agenerate(self, *args: Any, **kwargs: Any) -> Any:
        try:
            self._started.set()
            await asyncio.Future()
        finally:
            self._cleaned.set()


@pytest.mark.anyio
async def test_cancelled_run_releases_its_slot() -> None:
    model = HangingModel()
    explorer = TopologyExplorer(lambda: model, OrderBook(), max_concurrent=1)
    request = ExplorerRequest(task="x", mode="explicit", topology="react")
    agent = explorer.prepare(request)

    async def consume() -> None:
        async for _ in explorer.run(request, agent):
            pass

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(model._started.wait(), timeout=5)
        assert explorer.active == 1
        with pytest.raises(ExplorerError):
            explorer.prepare(request)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert model._cleaned.is_set()
    assert explorer.active == 0
    explorer.prepare(request).close()


def test_concurrent_admission_never_exceeds_the_limit(
    scripted: Callable[..., ScriptedModel],
) -> None:
    explorer = TopologyExplorer(scripted, OrderBook(), max_concurrent=2)
    request = ExplorerRequest(task="x", mode="explicit", topology="react")
    barrier = threading.Barrier(8)

    refused: list[int] = []

    def admit() -> ExplorerRun | None:
        barrier.wait()
        try:
            return explorer.prepare(request)
        except ExplorerError as error:
            refused.append(error.status)
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        admitted = [run for run in pool.map(lambda _: admit(), range(8)) if run]
    assert len(admitted) == 2
    assert refused == [429] * 6
    assert explorer.active == 2
    for run in admitted:
        run.close()
        run.close()
    assert explorer.active == 0


def test_runs_that_never_stream_or_fail_to_prepare_release_their_slot(
    scripted: Callable[..., ScriptedModel],
) -> None:
    explorer = TopologyExplorer(scripted, OrderBook(), max_concurrent=1)
    invalid = ExplorerRequest(
        task="x", mode="explicit", topology="supervisor", use_workers=False
    )
    with pytest.raises(ExplorerError, match="requires workers"):
        explorer.prepare(invalid)
    assert explorer.active == 0

    closed: list[bool] = []
    admitted = explorer.prepare(
        ExplorerRequest(task="x", mode="explicit", topology="react")
    )
    original = admitted.agent.close
    admitted.agent.close = lambda: (closed.append(True), original())[1]  # type: ignore[method-assign]
    admitted.close()
    assert closed == [True]
    assert explorer.active == 0


def test_streamed_runs_release_their_slot(client: TestClient) -> None:
    # The app admits three concurrent runs; a leaked slot would refuse the fourth.
    for _ in range(4):
        records = run(client, task="Anything", mode="explicit", topology="react")
        assert records[-1]["type"] == "error"
