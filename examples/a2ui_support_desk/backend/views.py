"""A2UI v1.0 basic-catalog components for the support desk surfaces."""

from __future__ import annotations

from typing import Any

from backend.a2ui import Component
from backend.orders import APPROVAL_THRESHOLD, AUTOMATION_LIMIT, Order

DESK = "desk"
ORDERS = "orders"
EXAMPLES = (
    (
        "example_small",
        "Small refund",
        "Daniel Okafor was charged twice for order A-1005. Refund the duplicate "
        "charge of $64.50 and confirm the refund.",
    ),
    (
        "example_review",
        "Refund needing approval",
        "Maya Chen received order A-1002 with a cracked base. Check the order "
        "and refund it in full.",
    ),
    (
        "example_denied",
        "Above the automation limit",
        "Priya Raman wants a full refund for her standing desk, order A-1004.",
    ),
)


def text(cid: str, value: Any, *, caption: bool = False) -> Component:
    item: Component = {"id": cid, "component": "Text", "text": value}
    if caption:
        item["variant"] = "caption"
    return item


def button(
    cid: str,
    label: str,
    name: str,
    context: dict[str, Any] | None = None,
    *,
    variant: str = "default",
) -> list[Component]:
    event: dict[str, Any] = {"name": name}
    if context:
        event["context"] = context
    return [
        {
            "id": cid,
            "component": "Button",
            "child": f"{cid}_label",
            "variant": variant,
            "action": {"event": event},
        },
        text(f"{cid}_label", label),
    ]


def column(cid: str, children: list[str]) -> Component:
    return {"id": cid, "component": "Column", "children": children}


def row(cid: str, children: list[str], *, justify: str = "start") -> Component:
    return {
        "id": cid,
        "component": "Row",
        "children": children,
        "justify": justify,
        "align": "center",
    }


def desk_surface() -> tuple[list[Component], dict[str, Any]]:
    """The request form: a two-way bound text field and example prompts."""
    example_buttons = [
        part
        for cid, label, prompt in EXAMPLES
        for part in button(cid, label, "use_example", {"prompt": prompt})
    ]
    components = [
        column(
            "root",
            ["desk_title", "desk_intro", "request", "examples", "submit_row", "notice"],
        ),
        text("desk_title", "## New support request"),
        text(
            "desk_intro",
            f"Refunds up to ${APPROVAL_THRESHOLD:.0f} run automatically, larger "
            f"ones wait for your approval, and refunds above "
            f"${AUTOMATION_LIMIT:.0f} are denied by policy.",
            caption=True,
        ),
        {
            "id": "request",
            "component": "TextField",
            "label": "Customer request",
            "value": {"@path": "/request"},
            "placeholder": "Describe what the customer needs",
            "variant": "longText",
        },
        row("examples", [cid for cid, _, _ in EXAMPLES]),
        *example_buttons,
        row("submit_row", ["submit"], justify="end"),
        *button(
            "submit",
            "Run agent",
            "submit_request",
            {"request": {"@path": "/request"}},
            variant="primary",
        ),
        text("notice", {"@path": "/notice"}, caption=True),
    ]
    return components, {"request": "", "notice": ""}


def _order_id(order: Order) -> str:
    return order.id.replace("-", "_").lower()


def orders_surface(orders: list[Order]) -> tuple[list[Component], dict[str, Any]]:
    """One card per order; statuses are bound to the data model."""
    components: list[Component] = [
        column("root", ["orders_title", *(f"{_order_id(o)}_card" for o in orders)]),
        text("orders_title", "## Orders"),
    ]
    for order in orders:
        key = _order_id(order)
        components += [
            {"id": f"{key}_card", "component": "Card", "child": f"{key}_body"},
            column(f"{key}_body", [f"{key}_heading", f"{key}_detail", f"{key}_status"]),
            text(f"{key}_heading", f"**{order.id}** · {order.item}"),
            text(
                f"{key}_detail",
                f"{order.customer} · ${order.amount:.2f} · placed {order.placed_at}",
                caption=True,
            ),
            text(f"{key}_status", {"@path": f"/orders/{order.id}/label"}),
        ]
    return components, {"orders": orders_data(orders)}


def orders_data(orders: list[Order]) -> dict[str, Any]:
    return {
        order.id: {
            "status": order.status,
            "label": _status_label(order),
        }
        for order in orders
    }


def _status_label(order: Order) -> str:
    status = order.status.replace("_", " ")
    if order.refunded:
        return f"Status: {status} (refunded ${order.refunded:.2f})"
    return f"Status: {status}"


ANSWER_PLACEHOLDER = "_The agent is working on this request..._"


def run_surface(number: int, request: str) -> tuple[list[Component], dict[str, Any]]:
    """The live view of one agent run."""
    components = [
        column("root", ["body"]),
        column(
            "body",
            [
                "heading",
                "request",
                "status",
                "topology",
                "divider",
                "timeline_title",
                "timeline",
                "answer_title",
                "answer",
                "controls",
            ],
        ),
        text("heading", f"### Run {number}"),
        text("request", {"@path": "/request"}, caption=True),
        text("status", {"@path": "/status_label"}),
        text("topology", {"@path": "/topology_label"}, caption=True),
        {"id": "divider", "component": "Divider"},
        text("timeline_title", "**Execution**"),
        {
            "id": "timeline",
            "component": "List",
            "children": [],
            "direction": "vertical",
        },
        text("answer_title", "**Answer**"),
        text("answer", {"@path": "/answer"}),
        *controls(running=True),
    ]
    data = {
        "request": request,
        "status": "running",
        "status_label": status_label("running"),
        "topology_label": "Topology: analysing the request",
        "answer": ANSWER_PLACEHOLDER,
        "review": {"reason": ""},
    }
    return components, data


STATUS_LABELS = {
    "running": "⏳ Running",
    "awaiting_approval": "✋ Waiting for your approval",
    "resuming": "⏳ Resuming after your decision",
    "completed": "✅ Completed",
    "rejected": "🚫 Completed; the reviewer rejected the action",
    "cancelled": "⏹ Cancelled",
    "failed": "⚠️ Failed",
}


def status_label(status: str) -> str:
    return f"Status: {STATUS_LABELS[status]}"


def controls(*, running: bool) -> list[Component]:
    if running:
        return [
            row("controls", ["cancel"], justify="end"),
            *button("cancel", "Cancel run", "cancel_run"),
        ]
    return [
        row("controls", ["dismiss"], justify="end"),
        *button("dismiss", "Dismiss", "dismiss_run", variant="borderless"),
    ]


def timeline_entry(cid: str, message: str) -> Component:
    # Caption text renders as plain emphasis, so entries use the Markdown body variant.
    return text(cid, message)


def approval_card(
    action_id: str, tool: str, arguments: dict[str, Any], rule: str
) -> list[Component]:
    """An approval request bound to the exact action agentbarrier recorded."""
    amount = arguments.get("amount")
    summary = (
        f"Refund **${amount:.2f}** for order **{arguments.get('order_id')}**"
        if tool == "issue_refund" and isinstance(amount, int | float)
        else f"Run `{tool}`"
    )
    decision = {"action_id": action_id, "reason": {"@path": "/review/reason"}}
    return [
        {"id": "approval", "component": "Card", "child": "approval_body"},
        column(
            "approval_body",
            [
                "approval_title",
                "approval_summary",
                "approval_rule",
                "approval_reason",
                "approval_buttons",
            ],
        ),
        text("approval_title", "#### Approval required"),
        text("approval_summary", summary),
        text(
            "approval_rule",
            f"Policy rule: {rule}. Reason given by the agent: "
            f"{arguments.get('reason', 'none')}",
            caption=True,
        ),
        {
            "id": "approval_reason",
            "component": "TextField",
            "label": "Reviewer note (optional)",
            "value": {"@path": "/review/reason"},
            "variant": "shortText",
        },
        row("approval_buttons", ["reject", "approve"], justify="end"),
        *button("reject", "Reject", "reject_action", decision),
        *button(
            "approve", "Approve refund", "approve_action", decision, variant="primary"
        ),
    ]
