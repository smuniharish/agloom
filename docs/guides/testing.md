# Test agents

This guide shows how to test agents you build with Agloom: deterministic unit
tests with a scripted chat model, assertions on tool calls, events, and loop
state, property-based tests for policies and execution selection, and a small
set of live-model tests.

**Goal:** fast, offline tests that fail when your agent's tools, policies, or
decisions change, plus a few end-to-end checks against a real model.

## Prerequisites

- `pytest`; optionally [Hypothesis](https://hypothesis.readthedocs.io/) for
  property-based tests.
- Your agent's construction factored into a function that accepts the model,
  so tests can pass a scripted one.

Everything around the model is code: execution selection, routing, policies,
limits, and loop decisions. A scripted model makes all of it deterministic.

## Write a scripted chat model

Agloom needs tool calling, and its own decisions use structured output, which
LangChain implements as a tool call named after the schema. A small model
that returns scripted responses and supports `bind_tools` covers every path:

```python
import itertools
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

_ids = itertools.count(1)


class ScriptedModel(BaseChatModel):
    """Returns scripted responses in order and records every prompt."""

    responses: list[AIMessage]
    prompts: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.prompts.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=self.responses.pop(0))])

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self.bind(tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs)


def call(name: str, **args: Any) -> AIMessage:
    """A response that calls one tool or structured-output schema."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{next(_ids)}"}])
```

Pin a topology with `TopologyConfig(pattern=...)` to skip task analysis and
keep scripts short. When a test covers a model decision, script it by its
schema name:

| Decision | Schema name |
| --- | --- |
| Execution selection (automatic or allow-list) | `TaskAnalysis` |
| Supervisor routing | `SupervisorRoute` |
| Swarm handoff | `SwarmTurn` |
| Planner plan | `Plan` |
| Reflection review | `Review` |
| `ModelLoopEvaluator` assessment | `LoopAssessment` |

Topologies that run branches in parallel (Planner and Blackboard) call the
model concurrently, so answer from the prompt content instead of a fixed
order.

## Write unit tests

```python
import pytest
from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)
from langchain_core.tools import tool

from agloom import (
    AgentConfig,
    EventName,
    ObservabilityConfig,
    PolicyManager,
    PolicyViolationError,
    TopologyConfig,
    create_agent,
)

refunds: list[str] = []


@tool
def refund_order(order_id: str, amount: float) -> str:
    """Refund an order."""
    refunds.append(order_id)
    return f"refunded {amount} for {order_id}"


def test_tool_runs_once():
    refunds.clear()
    model = ScriptedModel(
        responses=[
            call("refund_order", order_id="A-1", amount=20),
            AIMessage(content="Refunded order A-1."),
        ]
    )
    agent = create_agent(
        AgentConfig(model=model, tools=[refund_order], topology=TopologyConfig(pattern="react"))
    )

    assert agent.invoke("Refund 20 for order A-1.").content == "Refunded order A-1."
    assert refunds == ["A-1"]


def test_simple_requests_run_direct():
    events = []
    model = ScriptedModel(
        responses=[
            call("TaskAnalysis", complexity=0, estimated_steps=1),
            AIMessage(content="Hello!"),
        ]
    )
    agent = create_agent(
        AgentConfig(
            model=model,
            tools=[refund_order],
            observability=ObservabilityConfig(observers=[events.append]),
        )
    )

    assert agent.invoke("Hi").content == "Hello!"
    selected = next(event for event in events if event.name == EventName.TOPOLOGY_SELECTED)
    assert selected.payload["mode"] == "direct"


def test_policy_blocks_large_refunds(tmp_path):
    refunds.clear()
    policy = PolicyManager(
        policy=RuntimePolicy(
            version="test",
            rules=(
                PolicyRule(
                    "deny large refunds",
                    PolicyEffect.DENY,
                    tool="refund_order",
                    conditions=(ArgumentCondition("amount", ConditionOperator.GT, 1000),),
                ),
                PolicyRule("allow refunds", PolicyEffect.ALLOW, tool="refund_order"),
            ),
        ),
        store=SQLiteRuntimeStore(tmp_path / "agentbarrier.db"),
    )
    model = ScriptedModel(responses=[call("refund_order", order_id="A-1", amount=5000)])
    agent = create_agent(
        AgentConfig(
            model=model,
            tools=[refund_order],
            topology=TopologyConfig(pattern="react"),
            policy=policy,
        )
    )

    with pytest.raises(PolicyViolationError) as denied:
        agent.invoke("Refund 5000 for order A-1.")
    assert denied.value.rule == "deny large refunds"
    assert refunds == []
```

What to assert on:

| To check | Use |
| --- | --- |
| Tool calls and arguments | Record calls inside your tools, or inspect the messages returned by `agent.invoke({"messages": [...]})` |
| Decisions | Collect events with `ObservabilityConfig(observers=[events.append])` and assert on `TopologySelected`, `ToolCallDenied`, `ApprovalRequired`, or `LoopIterationCompleted` payloads |
| Prompts | `model.prompts` shows exactly what the model received |
| Loops | `agent.invoke_loop(...)` returns the typed state; assert on `state.termination_reason`, `state.iteration`, and `state.history` |
| Pauses | `pytest.raises(ExecutionPaused)` and the interrupt `value` |

## Test approvals and resume

Use `InMemorySaver`, a permissive authorizer, and an agentbarrier
`SQLiteRuntimeStore` in a temporary directory:

```python
from agloom import ResumeRequest

from agentbarrier import Decision
from langgraph.checkpoint.memory import InMemorySaver

from agloom import APPROVAL_INTERRUPT, CheckpointConfig, ExecutionPaused


@tool
def refund(request_id: str, order_id: str, amount: float) -> str:
    """Refund an order once per request id."""
    refunds.append(order_id)
    return f"refunded {amount} for {order_id}"


def test_refund_waits_for_approval(tmp_path):
    refunds.clear()
    policy = PolicyManager(
        policy=RuntimePolicy(
            version="test",
            rules=(PolicyRule("review refunds", PolicyEffect.REQUIRE_APPROVAL, tool="refund"),),
        ),
        store=SQLiteRuntimeStore(tmp_path / "agentbarrier.db"),
        consequential={"refund": "request_id"},
    )
    model = ScriptedModel(
        responses=[
            call("refund", request_id="R-1", order_id="A-1", amount=500),
            AIMessage(content="Refunded."),
        ]
    )
    agent = create_agent(
        AgentConfig(
            model=model,
            tools=[refund],
            topology=TopologyConfig(pattern="react"),
            policy=policy,
            checkpoint=CheckpointConfig(
                checkpointer=InMemorySaver(), authorizer=lambda thread_id: True
            ),
        )
    )
    config = {"configurable": {"thread_id": "test-1"}}

    with pytest.raises(ExecutionPaused) as paused:
        agent.invoke("Refund 500 for order A-1.", config)
    approval = paused.value.interrupts[0].value
    assert approval["type"] == APPROVAL_INTERRUPT
    assert refunds == []

    policy.store.decide(approval["action_id"], Decision.APPROVE, decided_by="test")
    assert agent.resume(ResumeRequest(config=config)).content == "Refunded."
    assert refunds == ["A-1"]
```

Set `LANGGRAPH_STRICT_MSGPACK=true` in the test environment so checkpoint
serialization problems fail in tests, not in production.

## Add property-based tests

Policies and the default execution strategy are pure functions, which suits
[Hypothesis](https://hypothesis.readthedocs.io/):

```python
from hypothesis import given
from hypothesis import strategies as st

from agloom import StrategyEngine, TaskAnalysis, TopologyName

support_policy = RuntimePolicy(
    version="support",
    rules=(
        PolicyRule(
            "review refunds over 100",
            PolicyEffect.REQUIRE_APPROVAL,
            tool="refund_order",
            conditions=(ArgumentCondition("amount", ConditionOperator.GT, 100),),
        ),
        PolicyRule("allow refunds", PolicyEffect.ALLOW, tool="refund_order"),
    ),
)


@given(st.floats(min_value=100.01, max_value=1e9, allow_nan=False))
def test_large_refunds_always_need_approval(amount):
    decision = support_policy.evaluate("refund_order", {"amount": amount})
    assert decision.effect is PolicyEffect.REQUIRE_APPROVAL


@given(st.text(min_size=1).filter(lambda name: name.strip() and name != "refund_order"))
def test_every_other_tool_is_denied(tool_name):
    assert support_policy.evaluate(tool_name, {}).effect is PolicyEffect.DENY


@given(st.integers(0, 10), st.integers(1, 128))
def test_tool_only_tasks_use_react(complexity, steps):
    analysis = TaskAnalysis(complexity=complexity, estimated_steps=steps, requires_tools=True)
    assert StrategyEngine().decide(analysis).topology is TopologyName.REACT
```

If you supply a custom `Strategy` through `TopologyConfig(strategy=...)`, test
it the same way.

## Test MCP tools without a network

Register in-process `FastMCP` servers on an `MCPRuntime`, with
`refresh=RefreshPolicy(on_register=True)` so their tools are discovered
before the agent runs, and use the async API (`ainvoke`, `astream`). See
[MCP](../integrations/mcp.md).

## Keep a few live-model tests

Keep a small suite of end-to-end tests against a real model, gated by a pytest
marker and credentials from the environment. Assert on facts (tool calls made,
order ids mentioned, termination reasons) rather than exact wording. The
[examples](../examples/index.md) follow this style.

## Expected result

Unit, approval, and property-based tests run offline in seconds and fail when
a tool, rule, or decision changes; live-model tests confirm the end-to-end
behavior on a schedule or before releases.

## Related

- [Write policies](writing-policies.md): testing rules directly.
- [Observability](../concepts/observability.md): the event catalog to assert on.
- [Human-in-the-loop and resume](human-in-the-loop.md): pauses and resume.
