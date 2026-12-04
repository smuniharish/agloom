"""Support desk workflows with a scripted model: governance, approval, cancellation."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from a2ui.core.basic_catalog.v1_0 import BasicCatalog
from a2ui.core.processing.message_processor import (
    MessageProcessor,
    MessageProcessorOptions,
)
from backend.a2ui import VALIDATION, Subscriber
from backend.desk import DeskError, Session, SupportDesk
from langchain_core.messages import AIMessage
from tests.conftest import ScriptedModel, call

pytestmark = pytest.mark.anyio
DeskFactory = Callable[[Any], SupportDesk]


def drain(subscriber: Subscriber) -> list[dict[str, Any]]:
    messages = []
    while not subscriber.queue.empty():
        message = subscriber.queue.get_nowait()
        assert message is not None
        messages.append(message)
    return messages


def renderer_accepts(messages: list[dict[str, Any]]) -> None:
    """Replay the stream into an independent strict processor, as a renderer would."""
    processor = MessageProcessor(
        [BasicCatalog()], options=MessageProcessorOptions(validation_config=VALIDATION)
    )
    assert processor.process_messages_with_errors(messages) == []


async def settle(session: Session, surface: str, *states: str) -> None:
    async with asyncio.timeout(10):
        while session.runs[surface].status not in states:  # noqa: ASYNC110
            await asyncio.sleep(0.02)


def refund(order_id: str, amount: float, call_id: str = "refund") -> AIMessage:
    return call(
        "issue_refund",
        call_id,
        request_id=f"RF-{order_id}",
        order_id=order_id,
        amount=amount,
        reason="customer request",
    )


async def test_small_refund_runs_without_approval(
    make_desk: DeskFactory, scripted: Callable[..., ScriptedModel]
) -> None:
    desk = make_desk(
        scripted(
            call("lookup_order", "lookup", order_id="A-1005"),
            refund("A-1005", 64.5),
            AIMessage(content="Refunded **$64.50** for A-1005."),
        )
    )
    session = desk.create_session()
    subscriber = session.hub.subscribe()

    await desk.handle(session, "submit_request", {"request": "Refund A-1005 duplicate"})
    await settle(session, "run_1", "completed", "failed")

    data = session.hub.data("run_1")
    assert data["status"] == "completed", data["answer"]
    assert "$64.50" in data["answer"]
    order = desk.book.get("A-1005")
    assert order is not None
    assert order.refunded == 64.5
    assert session.hub.data("orders")["orders"]["A-1005"]["status"] == "refunded"
    assert session.hub.data("desk")["request"] == ""
    renderer_accepts(drain(subscriber))


async def test_large_refund_waits_for_approval_and_runs_once(
    make_desk: DeskFactory, scripted: Callable[..., ScriptedModel]
) -> None:
    desk = make_desk(
        scripted(
            call("lookup_order", "lookup", order_id="A-1002"),
            refund("A-1002", 249),
            AIMessage(content="Refunded $249.00 for A-1002."),
        )
    )
    session = desk.create_session()
    subscriber = session.hub.subscribe()

    await desk.handle(session, "submit_request", {"request": "Refund A-1002 in full"})
    await settle(session, "run_1", "awaiting_approval", "failed")

    run = session.runs["run_1"]
    assert run.approval is not None
    assert run.approval.arguments["amount"] == 249
    assert "approval" in session.hub.components("run_1")
    order = desk.book.get("A-1002")
    assert order is not None
    assert order.refunded == 0

    with pytest.raises(DeskError, match="already in progress"):
        await desk.handle(session, "submit_request", {"request": "Another one"})

    await desk.handle(
        session,
        "approve_action",
        {"action_id": run.approval.action_id, "reason": "Photo confirms damage"},
    )
    await settle(session, "run_1", "completed", "failed")

    assert session.hub.data("run_1")["status"] == "completed"
    order = desk.book.get("A-1002")
    assert order is not None
    assert order.refunded == 249
    assert len(desk.book.refunds()) == 1
    body = session.hub.components("run_1")["body"]
    assert "approval" not in body["children"]
    renderer_accepts(drain(subscriber))


async def test_rejected_refund_never_runs(
    make_desk: DeskFactory, scripted: Callable[..., ScriptedModel]
) -> None:
    model = scripted(
        refund("A-1002", 249),
        AIMessage(content="The refund was not approved; escalating."),
    )
    desk = make_desk(model)
    session = desk.create_session()
    await desk.handle(session, "submit_request", {"request": "Refund A-1002"})
    await settle(session, "run_1", "awaiting_approval", "failed")
    approval = session.runs["run_1"].approval
    assert approval is not None

    await desk.handle(session, "reject_action", {"action_id": approval.action_id})
    await settle(session, "run_1", "rejected", "failed")

    data = session.hub.data("run_1")
    assert data["status"] == "rejected"
    assert data["answer"] == "The refund was not approved; escalating."
    assert desk.book.refunds() == []
    assert "rejected" in str(model.received[-1][-1].content).lower()
    timeline = session.hub.components("run_1")
    assert any("reviewer's rejection" in str(c.get("text")) for c in timeline.values())
    with pytest.raises(DeskError, match="no longer pending"):
        await desk.handle(session, "approve_action", {"action_id": approval.action_id})


async def test_refund_above_limit_is_denied_by_policy(
    make_desk: DeskFactory, scripted: Callable[..., ScriptedModel]
) -> None:
    model = scripted(
        refund("A-1004", 1480),
        AIMessage(content="This refund needs manual handling."),
    )
    desk = make_desk(model)
    session = desk.create_session()
    await desk.handle(session, "submit_request", {"request": "Refund A-1004"})
    await settle(session, "run_1", "completed", "failed")

    assert desk.book.refunds() == []
    tool_reply = model.received[-1][-1]
    assert "denied" in str(tool_reply.content).lower()
    timeline = session.hub.components("run_1")
    assert any("Policy denied" in str(c.get("text")) for c in timeline.values())


async def test_cancel_stops_a_running_agent(
    make_desk: DeskFactory, scripted: Callable[..., ScriptedModel]
) -> None:
    started = asyncio.Event()

    class SlowModel(ScriptedModel):
        async def _agenerate(self, *args: Any, **kwargs: Any) -> Any:
            started.set()
            await asyncio.sleep(30)
            raise AssertionError("not cancelled")

    desk = make_desk(SlowModel())
    session = desk.create_session()
    await desk.handle(session, "submit_request", {"request": "Slow request"})
    await asyncio.wait_for(started.wait(), 5)

    await desk.handle(session, "cancel_run", {})
    await settle(session, "run_1", "cancelled")

    assert session.hub.data("run_1")["status"] == "cancelled"
    await desk.handle(session, "dismiss_run", {"surface": "run_1"})
    assert "run_1" not in session.hub


async def test_model_failure_is_reported_safely(
    make_desk: DeskFactory, scripted: Callable[..., ScriptedModel]
) -> None:
    desk = make_desk(scripted())
    session = desk.create_session()
    await desk.handle(session, "submit_request", {"request": "Anything"})
    await settle(session, "run_1", "failed", "completed")

    data = session.hub.data("run_1")
    assert data["status"] == "failed"
    assert "scripted model" not in data["answer"]
    assert session.active_run() is None


async def test_sessions_are_isolated(
    make_desk: DeskFactory, scripted: Callable[..., ScriptedModel]
) -> None:
    desk = make_desk(scripted(AIMessage(content="Hello.")))
    first, second = desk.create_session(), desk.create_session()

    await desk.handle(first, "use_example", {"prompt": "Only for the first"})
    await desk.handle(first, "submit_request", {"request": "Hi"})
    await settle(first, "run_1", "completed", "failed")

    assert first.id != second.id
    assert "run_1" not in second.hub
    assert second.hub.data("desk")["request"] == ""
    assert not desk._owns_thread(f"{second.id}:1")
    assert desk._owns_thread(f"{first.id}:1")


@pytest.mark.parametrize(
    ("name", "context", "status"),
    [
        ("unknown", {}, 400),
        ("submit_request", {"request": "  "}, 422),
        ("submit_request", {"request": "x" * 2_001}, 422),
        ("cancel_run", {}, 409),
        ("dismiss_run", {}, 409),
    ],
)
async def test_invalid_actions_are_rejected(
    make_desk: DeskFactory,
    scripted: Callable[..., ScriptedModel],
    name: str,
    context: dict[str, Any],
    status: int,
) -> None:
    desk = make_desk(scripted())
    session = desk.create_session()
    with pytest.raises(DeskError) as error:
        await desk.handle(session, name, context)
    assert error.value.status == status
