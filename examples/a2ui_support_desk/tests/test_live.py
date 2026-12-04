"""Live checks against the model configured by EXPLABS_* (run with ``-m live``).

The repository-root ``.env`` is loaded when present; variables already set in
the environment take precedence. These tests exercise adaptive topology
selection, the model loop evaluator, real tool calling, and policy approval.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from backend import views
from backend.app import chat_model
from backend.desk import Session, SupportDesk
from backend.explorer import ExplorerRequest, TopologyExplorer, catalogue
from dotenv import load_dotenv

pytestmark = [pytest.mark.live, pytest.mark.anyio]
FINISHED = ("completed", "rejected", "failed", "cancelled")
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


@pytest.fixture
async def desk(tmp_path: Path) -> AsyncIterator[SupportDesk]:
    load_dotenv(ENV_FILE)
    if not os.getenv("EXPLABS_API_KEY"):
        pytest.skip("EXPLABS_API_KEY is not configured")
    desk = SupportDesk(chat_model, state_dir=tmp_path)
    yield desk
    await desk.close()


async def until(session: Session, *states: str) -> str:
    async with asyncio.timeout(300):
        while session.runs["run_1"].status not in states:  # noqa: ASYNC110
            await asyncio.sleep(0.2)
    return session.runs["run_1"].status


async def test_live_refund_requires_and_honours_approval(desk: SupportDesk) -> None:
    session = desk.create_session()
    _, _, prompt = views.EXAMPLES[1]
    await desk.handle(session, "submit_request", {"request": prompt})

    status = await until(session, "awaiting_approval", *FINISHED)
    assert status == "awaiting_approval", session.hub.data("run_1")["answer"]
    approval = session.runs["run_1"].approval
    assert approval is not None
    assert approval.tool == "issue_refund"
    assert approval.arguments["order_id"] == "A-1002"
    order = desk.book.get("A-1002")
    assert order is not None
    assert order.refunded == 0

    await desk.handle(
        session, "approve_action", {"action_id": approval.action_id, "reason": "ok"}
    )
    status = await until(session, *FINISHED)

    data = session.hub.data("run_1")
    assert status == "completed", data["answer"]
    assert data["answer"].strip()
    assert data["topology_label"] != "Topology: analysing the request"
    order = desk.book.get("A-1002")
    assert order is not None
    assert order.refunded > 0


async def explore(desk: SupportDesk, **body: object) -> dict[str, Any]:
    explorer = TopologyExplorer(chat_model, desk.book)
    request = ExplorerRequest.model_validate(body)
    records = [r async for r in explorer.run(request, explorer.prepare(request))]
    return records[-1]


@pytest.mark.parametrize("info", catalogue()["topologies"], ids=lambda i: i["id"])
async def test_live_explicit_topology_executes(
    desk: SupportDesk, info: dict[str, object]
) -> None:
    result = await explore(
        desk,
        task=info["example"],
        mode="explicit",
        topology=info["id"],
        composition=["react", "reflection"] if info["id"] == "hybrid" else [],
    )
    assert result["type"] == "result", result
    assert result["selected"]["topology"] == info["id"]
    assert str(result["answer"]).strip()
    if info["requires_workers"]:
        assert result["workers"], result


async def test_live_automatic_selection_chooses_and_reports(desk: SupportDesk) -> None:
    greeting = await explore(desk, task="Hi! What can you help with?", mode="auto")
    assert greeting["type"] == "result", greeting
    assert greeting["selected"]["mode"] in {"direct", "topology"}  # type: ignore[index]

    restricted = await explore(
        desk,
        task="Compare the refundable balances of orders A-1001 and A-1002.",
        mode="auto",
        candidates=["react", "planner"],
    )
    assert restricted["type"] == "result", restricted
    assert restricted["selected"]["topology"] in {"react", "planner"}  # type: ignore[index]
