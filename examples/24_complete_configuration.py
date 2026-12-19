"""An integrated customer-support agent configuration.

This local demo owns every external component. It stores policy actions in
a temporary SQLite database. Checkpoints, the default feedback backend, and
collected metrics are in memory. It does not demonstrate recovery after
restart, export telemetry, or implement multi-tenant authentication.
The model is scripted so approval, resumption, feedback, and metrics can be
verified without credentials.

* tools, automatic selection within an allow-list (ReAct, Planner,
  Reflection), and bounds on plan length and parallel fan-out;
* ContextSage middleware that keeps long conversations within budget;
* a PolicyManager: order lookups are allowed, refunds above $100 need a human
  approval and run at most once per request (agentbarrier), everything else is denied;
* a checkpointer with a demo thread-prefix check;
* Loop Engineering with the model evaluator, a retry, and budgets;
* human feedback through feedback-manager;
* OpenTelemetry metrics and an event callable.

Run:
    uv run python examples/24_complete_configuration.py
"""

import asyncio
import json
import tempfile
from contextlib import closing
from pathlib import Path

from _offline import DemoModel, ModelCall, call_tool
from _support import metric_points
from agentbarrier import Decision
from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)
from contextsage import BudgetConfig, ContextSageConfig, ModelBudget, ReductionConfig
from contextsage.integrations.langchain import (
    IntelligentSummarizationMiddleware,
    LangChainMiddlewareConfig,
    LangChainSummaryModel,
    LangChainTokenCounter,
)
from feedback_manager import (
    FeedbackCategory,
    FeedbackIdRequest,
    FeedbackManager,
    FeedbackSource,
    FeedbackStatus,
    FeedbackTarget,
    FeedbackTargetType,
    SubmitFeedbackRequest,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from agloom import (
    APPROVAL_INTERRUPT,
    AgentConfig,
    AgentEvent,
    CheckpointConfig,
    EventName,
    ExecutionLimits,
    ExecutionPaused,
    LoopConfig,
    LoopPolicy,
    ObservabilityConfig,
    PolicyManager,
    ResumeRequest,
    Telemetry,
    TelemetryConfig,
    TopologyConfig,
    create_agent,
)

TENANT = "acme"
ORDERS = {"A-1001": ("delivered damaged", 250.00)}

SUPPORT_POLICY = RuntimePolicy(
    version="support-2026-10",
    rules=(
        PolicyRule(
            "review large refunds",
            PolicyEffect.REQUIRE_APPROVAL,
            tool="issue_refund",
            conditions=(ArgumentCondition("amount", ConditionOperator.GT, 100),),
        ),
        PolicyRule("allow refunds", PolicyEffect.ALLOW, tool="issue_refund"),
        PolicyRule("allow order lookups", PolicyEffect.ALLOW, tool="lookup_order"),
    ),
)


def lookup_order(order_id: str) -> str:
    """Return the delivery status and the total of an order."""
    status, total = ORDERS.get(order_id, ("unknown", 0.0))
    return f"Order {order_id}: {status}, total ${total:.2f}."


def reply(call: ModelCall) -> AIMessage | str:
    latest = call.messages[-1]
    if "TaskAnalysis" in call.tools:
        return call_tool(
            "TaskAnalysis", complexity=2, estimated_steps=2, requires_tools=True
        )
    if "LoopAssessment" in call.tools:
        complete = json.loads(latest.text)["result"].startswith("Refunded $250.00")
        assert complete, "the evaluator needs the refund receipt"
        return call_tool(
            "LoopAssessment",
            objective_complete=True,
            progress=1,
            quality=1,
            next_step="complete",
        )
    if isinstance(latest, ToolMessage):
        if latest.name == "lookup_order":
            assert "delivered damaged" in latest.text
            assert "$250.00" in latest.text
            return call_tool(
                "issue_refund", request_id="RF-1001", order_id="A-1001", amount=250.0
            )
        assert latest.name == "issue_refund"
        return latest.text
    return call_tool("lookup_order", order_id="A-1001")


def authorize(thread_id: str) -> bool:
    """Accept the prefix for the demo's single trusted caller."""
    return thread_id.startswith(f"{TENANT}:")


def summarizer(model: BaseChatModel) -> IntelligentSummarizationMiddleware:
    """Summarize the history past 60,000 tokens, keeping the last 20 messages."""
    counter = LangChainTokenCounter()
    return IntelligentSummarizationMiddleware(
        LangChainMiddlewareConfig(
            context=ContextSageConfig(
                model=LangChainSummaryModel(model),
                budget=BudgetConfig(
                    target=ModelBudget(128_000),
                    summary=ModelBudget(64_000),
                    target_counter=counter,
                    summary_counter=counter,
                ),
                reduction=ReductionConfig(
                    trigger=("tokens", 60_000), keep=("messages", 20)
                ),
            )
        )
    )


async def main() -> None:
    reader = InMemoryMetricReader()
    telemetry = Telemetry(
        TelemetryConfig(service_name="support-agent", metric_readers=(reader,))
    )
    try:
        async with FeedbackManager() as feedback:
            await run_support_case(feedback, telemetry, reader)
    finally:
        telemetry.shutdown()


async def run_support_case(
    feedback: FeedbackManager, telemetry: Telemetry, reader: InMemoryMetricReader
) -> None:
    model = DemoModel(reply=reply)
    events: list[AgentEvent] = []
    refunds: list[str] = []
    thread = f"{TENANT}:conversation-88"
    config = {"configurable": {"thread_id": thread}}

    def issue_refund(request_id: str, order_id: str, amount: float) -> str:
        """Simulate a refund keyed by a request ID tracked by the policy store."""
        refunds.append(request_id)
        return f"Refunded ${amount:.2f} for order {order_id} (request {request_id})."

    with (
        tempfile.TemporaryDirectory() as folder,
        SQLiteRuntimeStore(Path(folder) / "agentbarrier.db") as store,
    ):
        agent_config = AgentConfig(
            model=model,
            tools=[lookup_order, issue_refund],
            system_prompt="You are Acme's support agent. Be concise and factual.",
            middleware=[summarizer(model)],
            topology=TopologyConfig(pattern=["react", "planner", "reflection"]),
            limits=ExecutionLimits(max_plan_steps=4, max_workers=2),
            policy=PolicyManager(
                policy=SUPPORT_POLICY,
                store=store,
                consequential={"issue_refund": "request_id"},
                namespace="support-agent",
                organization_id=TENANT,
                requested_by="support-agent",
            ),
            checkpoint=CheckpointConfig(
                checkpointer=InMemorySaver(), authorizer=authorize
            ),
            loop=LoopConfig(
                policy=LoopPolicy(
                    max_iterations=2,
                    allow_retry=True,
                    max_retries=1,
                    max_tool_calls=12,
                    max_duration=240,
                )
            ),
            feedback=feedback,
            observability=ObservabilityConfig(
                observers=[telemetry.observer(), events.append]
            ),
        )

        with closing(create_agent(agent_config)) as agent:
            note = await feedback.submit(
                SubmitFeedbackRequest(
                    source=FeedbackSource.HUMAN,
                    category=FeedbackCategory.COMMENT,
                    target=FeedbackTarget(type=FeedbackTargetType.THREAD, id=thread),
                    payload={
                        "text": "Priority account: apologize for the damaged delivery."
                    },
                )
            )
            try:
                await agent.ainvoke(
                    "Order A-1001 arrived damaged. Please refund the full order total "
                    "with request id RF-1001.",
                    config,
                )
            except ExecutionPaused as paused:
                approval = paused.interrupts[0].value
            else:
                raise AssertionError("a $250 refund must wait for approval")
            assert approval["type"] == APPROVAL_INTERRUPT, approval
            assert approval["tool"] == "issue_refund"
            assert approval["arguments"]["amount"] == 250
            assert not refunds
            print(f"Approval needed: {approval['tool']} {approval['arguments']}")
            store.decide(approval["action_id"], Decision.APPROVE, decided_by="lead")

            answer = await agent.aresume(ResumeRequest(config=config))
            assert answer.text == "Refunded $250.00 for order A-1001 (request RF-1001)."
            print(answer.text)

    handled = await feedback.get(FeedbackIdRequest(feedback_id=note.feedback_id))
    names = [event.name for event in events]
    outcomes = metric_points(reader, "agloom.policy.actions")
    assert refunds == ["RF-1001"], refunds
    assert EventName.APPROVAL_REQUIRED in names, names
    assert EventName.ACTION_EXECUTED in names, names
    assert handled is not None
    assert handled.status == FeedbackStatus.HANDLED
    assert {"agloom.policy.outcome": "executed"} in outcomes, outcomes
    print("Refund executed once:", refunds)


if __name__ == "__main__":
    asyncio.run(main())
