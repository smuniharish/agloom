"""Order data, the support tools the agent may call, and the refund policy."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
)
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

DATA = Path(__file__).with_name("data") / "orders.json"
APPROVAL_THRESHOLD = 100.0
AUTOMATION_LIMIT = 1000.0
POLICY_VERSION = "support-desk-v1"


class Order(BaseModel):
    id: str
    customer: str
    email: str
    item: str
    amount: float = Field(gt=0)
    placed_at: str
    status: str
    note: str
    refunded: float = 0.0

    @property
    def refundable(self) -> float:
        return round(self.amount - self.refunded, 2)


class OrderBook:
    """Thread-safe order store; refunds are idempotent per request ID."""

    def __init__(self, path: Path = DATA) -> None:
        self._lock = threading.Lock()
        raw = json.loads(path.read_text(encoding="utf-8"))
        self._orders = {item["id"]: Order.model_validate(item) for item in raw}
        self._refunds: dict[str, dict[str, object]] = {}

    def orders(self) -> list[Order]:
        with self._lock:
            return [order.model_copy() for order in self._orders.values()]

    def get(self, order_id: str) -> Order | None:
        with self._lock:
            order = self._orders.get(order_id.strip().upper())
            return order.model_copy() if order else None

    def find(self, customer: str) -> list[Order]:
        needle = customer.strip().lower()
        with self._lock:
            return [
                order.model_copy()
                for order in self._orders.values()
                if needle and needle in (order.customer.lower(), order.email.lower())
            ]

    def refunds(self) -> list[dict[str, object]]:
        with self._lock:
            return list(self._refunds.values())

    def refund(
        self, request_id: str, order_id: str, amount: float, reason: str
    ) -> dict[str, object]:
        """Refund an order once per request ID, never above its refundable balance."""
        with self._lock:
            if request_id in self._refunds:
                return self._refunds[request_id]
            order = self._orders.get(order_id.strip().upper())
            if order is None:
                raise ValueError(f"Unknown order: {order_id}")
            if not 0 < amount <= order.refundable:
                raise ValueError(
                    f"Refund amount must be above 0 and at most the refundable "
                    f"balance of {order.refundable:.2f}"
                )
            order.refunded = round(order.refunded + amount, 2)
            order.status = "refunded" if order.refundable == 0 else "partly_refunded"
            receipt: dict[str, object] = {
                "request_id": request_id,
                "order_id": order.id,
                "amount": amount,
                "reason": reason,
                "order_status": order.status,
            }
            self._refunds[request_id] = receipt
            return receipt


def make_tools(book: OrderBook) -> list[BaseTool]:
    @tool
    def lookup_order(order_id: str) -> str:
        """Return one order, including its refundable balance, by exact ID (A-1001)."""
        order = book.get(order_id)
        if order is None:
            raise ValueError(f"Unknown order: {order_id}")
        return json.dumps({**order.model_dump(), "refundable": order.refundable})

    @tool
    def find_customer_orders(customer: str) -> str:
        """List a customer's orders by their exact full name or email address."""
        return json.dumps(
            [
                {**order.model_dump(), "refundable": order.refundable}
                for order in book.find(customer)
            ]
        )

    @tool
    def issue_refund(request_id: str, order_id: str, amount: float, reason: str) -> str:
        """Refund part or all of one order.

        request_id identifies the customer's refund request, for example
        RF-A-1002; reuse it when retrying so the refund happens only once.
        """
        return json.dumps(book.refund(request_id, order_id, amount, reason))

    return [lookup_order, find_customer_orders, issue_refund]


REFUND_POLICY = RuntimePolicy(
    version=POLICY_VERSION,
    rules=(
        PolicyRule("allow order lookups", PolicyEffect.ALLOW, tool="lookup_order"),
        PolicyRule(
            "allow customer order search",
            PolicyEffect.ALLOW,
            tool="find_customer_orders",
        ),
        PolicyRule(
            "deny refunds above the automation limit",
            PolicyEffect.DENY,
            tool="issue_refund",
            conditions=(
                ArgumentCondition("amount", ConditionOperator.GT, AUTOMATION_LIMIT),
            ),
        ),
        PolicyRule(
            "review refunds above the approval threshold",
            PolicyEffect.REQUIRE_APPROVAL,
            tool="issue_refund",
            conditions=(
                ArgumentCondition("amount", ConditionOperator.GT, APPROVAL_THRESHOLD),
            ),
        ),
        PolicyRule("allow small refunds", PolicyEffect.ALLOW, tool="issue_refund"),
    ),
)
