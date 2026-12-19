"""Template: prove an Agloom policy allows, denies, and approves the right tool calls.

Copy this file into the project's tests, replace the tools and POLICY with the
application's own, and keep one test per rule. The tests run offline: they call
tools through `agent.execute_capability`, which enforces the same policy as
model tool calls, so no model is needed.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from agentbarrier.errors import ApprovalRequired
from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from agloom import (
    Agent,
    AgentConfig,
    CapabilityExecutionRequest,
    PolicyManager,
    PolicyViolationError,
    TopologyConfig,
    create_agent,
)

refunds: list[str] = []


def lookup_order(order_id: str) -> str:
    """Look up an order."""
    return f"{order_id}: delivered"


def refund(request_id: str, amount: int) -> str:
    """Refund an order."""
    refunds.append(request_id)
    return f"refunded {amount} for {request_id}"


POLICY = RuntimePolicy(
    version="support-v1",
    rules=(
        PolicyRule(
            "review large refunds",
            PolicyEffect.REQUIRE_APPROVAL,
            tool="refund",
            conditions=(ArgumentCondition("amount", ConditionOperator.GT, 100),),
        ),
        PolicyRule("allow refunds", PolicyEffect.ALLOW, tool="refund"),
        PolicyRule(
            "allow lookups of A orders",
            PolicyEffect.ALLOW,
            tool="lookup_order",
            conditions=(
                ArgumentCondition("order_id", ConditionOperator.STARTS_WITH, "A-"),
            ),
        ),
    ),
)


@pytest.fixture
def agent(tmp_path: Path) -> Iterator[Agent]:
    refunds.clear()
    store = SQLiteRuntimeStore(str(tmp_path / "barrier.db"))
    policy = PolicyManager(
        policy=POLICY, store=store, consequential={"refund": "request_id"}
    )
    # The model is never called: execute_capability runs tools directly.
    yield create_agent(
        AgentConfig(
            model=FakeListChatModel(responses=["unused"]),
            tools=[lookup_order, refund],
            topology=TopologyConfig(pattern="react"),
            policy=policy,
        )
    )
    store.close()


def test_an_allowed_call_runs(agent: Agent) -> None:
    assert agent.execute_capability(
        CapabilityExecutionRequest(name="lookup_order", input={"order_id": "A-1"})
    ) == ("A-1: delivered")


def test_a_call_no_rule_allows_is_denied(agent: Agent) -> None:
    with pytest.raises(PolicyViolationError):
        agent.execute_capability(
            CapabilityExecutionRequest(name="lookup_order", input={"order_id": "B-2"})
        )


def test_a_small_refund_runs_without_approval(agent: Agent) -> None:
    result = agent.execute_capability(
        CapabilityExecutionRequest(
            name="refund", input={"request_id": "r-1", "amount": 40}
        )
    )

    assert result == "refunded 40 for r-1"


def test_a_repeated_consequential_call_replays_the_result(agent: Agent) -> None:
    arguments = {"request_id": "r-2", "amount": 40}

    first = agent.execute_capability(
        CapabilityExecutionRequest(name="refund", input=arguments)
    )
    replayed = agent.execute_capability(
        CapabilityExecutionRequest(name="refund", input=arguments)
    )

    assert replayed == first
    assert refunds == ["r-2"]


def test_a_large_refund_needs_approval(agent: Agent) -> None:
    with pytest.raises(ApprovalRequired):
        agent.execute_capability(
            CapabilityExecutionRequest(
                name="refund", input={"request_id": "r-3", "amount": 500}
            )
        )
    assert refunds == []
