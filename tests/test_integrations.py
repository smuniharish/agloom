"""Ecosystem integrations with their real packages (offline, scripted models)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from agxai import XAIConfig, XAIRuntime
from behaviorweave import BehaviorEngine, InterventionType, PolicyRule
from behaviorweave.integrations.langchain import BehaviorWeaveMiddleware
from contextsage import (
    AnalysisConfig,
    BudgetConfig,
    ContextSageConfig,
    ModelBudget,
    ParsingOptions,
    ReductionConfig,
)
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
    FeedbackQuery,
    FeedbackSource,
    FeedbackTarget,
    FeedbackTargetType,
    SubmitFeedbackRequest,
)
from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from refresh_engine import (
    DiscoveryResult,
    RefreshEngine,
    RefreshEngineConfig,
    RefreshOperationContext,
    Resource,
    ResourceSnapshot,
    ResourceSource,
)

from agloom import (
    AgentConfig,
    CheckpointConfig,
    EventName,
    ExecutionPaused,
    LoopConfig,
    LoopEvaluationError,
    LoopInvocationRequest,
    LoopPolicy,
    LoopTerminationReason,
    ObservabilityConfig,
    ResumeRequest,
    TopologyConfig,
    behavior_signals,
    create_agent,
)
from helpers import (
    Call,
    EventLog,
    ScriptedChatModel,
    allow_threads,
    analysis,
    tool_call,
)

checked: list[str] = []


def test_langchain_human_review_of_tool_calls(
    model: Callable[..., ScriptedChatModel],
) -> None:
    restocked: list[tuple[str, int]] = []

    @tool
    def restock(sku: str, units: int) -> str:
        """Restock a product."""
        restocked.append((sku, units))
        return f"restocked {units} of {sku}"

    def respond(call: Call) -> Any:
        if call.last.type == "tool":
            return f"done: {call.last.text.splitlines()[-1]}"
        return tool_call("restock", {"sku": "SKU-778", "units": 40})

    agent = create_agent(
        AgentConfig(
            model=model(respond),
            tools=[restock],
            middleware=[HumanInTheLoopMiddleware(interrupt_on={"restock": True})],
            topology=TopologyConfig(pattern="react"),
            checkpoint=CheckpointConfig(
                checkpointer=InMemorySaver(), authorizer=allow_threads
            ),
        )
    )
    config = {"configurable": {"thread_id": "review"}}
    with pytest.raises(ExecutionPaused) as paused:
        agent.invoke("Restock 40 units of SKU-778.", config)
    request = paused.value.interrupts[0].value["action_requests"][0]
    assert (request["name"], request["args"]) == (
        "restock",
        {"sku": "SKU-778", "units": 40},
    )
    assert restocked == []
    edited = {"name": "restock", "args": {"sku": "SKU-778", "units": 20}}
    answer = agent.resume(
        ResumeRequest(
            config=config,
            value={"decisions": [{"type": "edit", "edited_action": edited}]},
        )
    )
    assert answer.text == "done: restocked 20 of SKU-778"
    assert restocked == [("SKU-778", 20)]


@tool
def check_inventory(sku: str) -> str:
    """Check inventory for a SKU."""
    checked.append(sku)
    return f"{sku}: 4 units"


def test_behaviorweave_stops_repeated_calls_and_the_loop(
    model: Callable[..., ScriptedChatModel],
) -> None:
    checked.clear()
    engine = BehaviorEngine(
        policies=[
            PolicyRule(
                policy_id="stop-repeats",
                pattern_id="repeated_tool_call",
                threshold=2,
                intervention=InterventionType.STOP,
                message="Stop repeating the same call.",
            )
        ]
    )

    def respond(call: Call) -> Any:
        if sum(message.type == "tool" for message in call.messages) >= 2:
            return "Giving up."
        return tool_call("check_inventory", {"sku": "A-1"})

    agent = create_agent(
        AgentConfig(
            model=model(respond),
            tools=[check_inventory],
            middleware=[
                BehaviorWeaveMiddleware(
                    engine, scope="tests", on_decision=behavior_signals
                )
            ],
            topology=TopologyConfig(pattern="react"),
        )
    )
    result = agent.invoke_loop(LoopInvocationRequest(input="Check A-1"))
    assert checked == ["A-1"]
    assert (
        result.state.termination_reason is LoopTerminationReason.BEHAVIOR_INTERVENTION
    )
    assert "stop" in result.state.history[0].observation.behavior_signals


def test_contextsage_summarizes_long_conversations(
    model: Callable[..., ScriptedChatModel],
) -> None:
    def respond(call: Call) -> Any:
        if any("working memory of an AI agent" in m.text for m in call.messages):
            return "Summary: the user asked about orders A-100 and B-200."
        return f"Answered with {len(call.messages)} messages."

    scripted = model(respond)
    conversation = []
    for index in range(6):
        conversation.append(
            HumanMessage(content=f"Question {index} about order A-100.")
        )
        conversation.append(AIMessage(content=f"Answer {index} about order B-200."))
    conversation.append(HumanMessage(content="Summarize the status."))
    counter = LangChainTokenCounter()
    agent = create_agent(
        AgentConfig(
            model=scripted,
            middleware=[
                IntelligentSummarizationMiddleware(
                    LangChainMiddlewareConfig(
                        context=ContextSageConfig(
                            model=LangChainSummaryModel(scripted),
                            budget=BudgetConfig(
                                target=ModelBudget(128_000),
                                summary=ModelBudget(64_000),
                                target_counter=counter,
                                summary_counter=counter,
                            ),
                            reduction=ReductionConfig(
                                trigger=("messages", 6), keep=("messages", 2)
                            ),
                            # Code detection downloads tree-sitter grammars;
                            # stay offline.
                            analysis=AnalysisConfig(
                                parsing=ParsingOptions(code_detector=None)
                            ),
                        )
                    )
                )
            ],
            topology=TopologyConfig(pattern="react"),
        )
    )
    answer = agent.invoke(conversation)
    final_call = scripted.calls[-1]
    assert answer.text == f"Answered with {len(final_call.messages)} messages."
    assert len(final_call.messages) < len(conversation)


def test_explainability_instruments_runs(
    model: Callable[..., ScriptedChatModel],
) -> None:
    runtime = XAIRuntime(XAIConfig(application_id="agloom-tests"))
    try:

        def respond(call: Call) -> Any:
            return analysis() if call.wants("TaskAnalysis") else "explained"

        agent = create_agent(
            AgentConfig(
                model=model(respond),
                observability=ObservabilityConfig(explainability=runtime),
            )
        )
        assert agent.xai is runtime
        assert agent.invoke("Explain").text == "explained"
        agent.flush()
        agent.close()
    finally:
        runtime.run_sync(runtime.close())


async def test_feedback_and_refresh_drive_the_loop(
    model: Callable[..., ScriptedChatModel],
) -> None:
    manager = FeedbackManager()
    await manager.submit(
        SubmitFeedbackRequest(
            source=FeedbackSource.HUMAN,
            category=FeedbackCategory.CORRECTION,
            target=FeedbackTarget(type=FeedbackTargetType.THREAD, id="thread-7"),
            payload={"text": "Cite the source document."},
        )
    )
    refreshed: list[str] = []

    class Source(ResourceSource):
        async def discover(self) -> DiscoveryResult:
            return DiscoveryResult([Resource("doc-1", version="2")])

        async def snapshot(self, resource: Resource, /) -> ResourceSnapshot:
            return ResourceSnapshot(resource.resource_id, content="fresh", version="2")

    async def operation(context: RefreshOperationContext, /) -> None:
        refreshed.append(context.resource.resource_id)

    engine = RefreshEngine(RefreshEngineConfig(source=Source(), operation=operation))

    def respond(call: Call) -> Any:
        if call.wants("TaskAnalysis"):
            return analysis()
        if call.wants("LoopAssessment"):
            complete = "updated report" in call.prompt
            return tool_call(
                "LoopAssessment",
                {
                    "objective_complete": complete,
                    "progress": 1.0 if complete else 0.3,
                    "quality": 0.9,
                    "feedback": [] if complete else ["Sources are stale."],
                    "next_step": "complete" if complete else "refresh",
                },
            )
        return "updated report" if refreshed else "stale report"

    scripted = model(respond)
    events = EventLog()
    agent = create_agent(
        AgentConfig(
            model=scripted,
            loop=LoopConfig(policy=LoopPolicy(max_iterations=3, allow_refresh=True)),
            feedback=manager,
            refresh=engine,
            observability=ObservabilityConfig(observers=[events]),
        )
    )
    try:
        result = await agent.ainvoke_loop(
            LoopInvocationRequest(
                input="Write the report",
                config={"configurable": {"thread_id": "thread-7"}},
            )
        )
    finally:
        await engine.close()
    assert result.result.text == "updated report"
    assert refreshed == ["doc-1"]
    assert EventName.LOOP_REFRESHED in events.names
    answers = [
        c
        for c in scripted.calls
        if not (c.wants("TaskAnalysis") or c.wants("LoopAssessment"))
    ]
    assert len(answers) == 2
    assert all("Cite the source document." in a.prompt for a in answers)
    recorded = await manager.query(FeedbackQuery(source=FeedbackSource.EVALUATOR))
    assert recorded
    assert recorded[0].payload["feedback"] == ["Sources are stale."]


class Crash(Exception):
    """Simulated process crash at an injected point."""


class FaultyFeedback:
    """A real `FeedbackManager` that crashes at chosen lifecycle steps."""

    def __init__(self, manager: FeedbackManager, *crash_on: str) -> None:
        self.manager = manager
        self.crash_on = set(crash_on)
        self.acknowledged: list[str] = []

    async def query(self, query: FeedbackQuery) -> Any:
        return await self.manager.query(query)

    async def acknowledge(self, request: FeedbackIdRequest) -> Any:
        self.acknowledged.append(str(request.feedback_id))
        await self.manager.acknowledge(request)
        if "acknowledge" in self.crash_on:
            raise Crash("after acknowledge")

    async def mark_handled(self, request: FeedbackIdRequest) -> Any:
        if "mark_handled" in self.crash_on:
            raise Crash("before mark_handled")
        await self.manager.mark_handled(request)

    async def submit(self, request: SubmitFeedbackRequest) -> Any:
        return await self.manager.submit(request)


class TestFeedbackDurability:
    """Human feedback is never lost and never applied twice across crashes."""

    NOTE = "Quote the incident ticket."

    async def _manager(self, thread: str) -> tuple[FeedbackManager, str]:
        manager = FeedbackManager()
        event = await manager.submit(
            SubmitFeedbackRequest(
                source=FeedbackSource.HUMAN,
                category=FeedbackCategory.CORRECTION,
                target=FeedbackTarget(type=FeedbackTargetType.THREAD, id=thread),
                payload={"text": self.NOTE},
            )
        )
        return manager, str(event.feedback_id)

    @staticmethod
    async def _status(manager: FeedbackManager, feedback_id: str) -> str:
        event = await manager.get(FeedbackIdRequest(feedback_id=UUID(feedback_id)))
        return str(event.status)

    @staticmethod
    def _agent(scripted: ScriptedChatModel, feedback: Any, saver: Any) -> Any:
        return create_agent(
            AgentConfig(
                model=scripted,
                loop=LoopConfig(policy=LoopPolicy(max_iterations=2)),
                feedback=feedback,
                checkpoint=CheckpointConfig(
                    checkpointer=saver, authorizer=allow_threads
                ),
            )
        )

    @staticmethod
    def _respond(fail_first_assessment: bool = False) -> Callable[[Call], Any]:
        failed: list[bool] = []

        def respond(call: Call) -> Any:
            if call.wants("TaskAnalysis"):
                return analysis()
            if call.wants("LoopAssessment"):
                if fail_first_assessment and not failed:
                    failed.append(True)
                    raise Crash("evaluator process died")
                return tool_call(
                    "LoopAssessment",
                    {
                        "objective_complete": True,
                        "progress": 1.0,
                        "quality": 0.9,
                        "feedback": [],
                        "next_step": "complete",
                    },
                )
            return "summary"

        return respond

    def _applied(self, scripted: ScriptedChatModel) -> int:
        return sum(
            self.NOTE in call.prompt
            for call in scripted.calls
            if not (call.wants("TaskAnalysis") or call.wants("LoopAssessment"))
        )

    async def test_crash_after_acknowledge_before_checkpoint(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        manager, feedback_id = await self._manager("crash-ack")
        saver = InMemorySaver()
        config: Any = {"configurable": {"thread_id": "crash-ack"}}
        first = model(self._respond())
        with pytest.raises(Crash):
            await self._agent(
                first, FaultyFeedback(manager, "acknowledge"), saver
            ).ainvoke_loop(LoopInvocationRequest(input="Summarize", config=config))
        assert await self._status(manager, feedback_id) == "acknowledged"
        assert self._applied(first) == 0

        restarted = model(self._respond())
        result = await self._agent(restarted, manager, saver).aresume(
            ResumeRequest(config=config)
        )
        assert result.text == "summary"
        assert self._applied(restarted) == 1
        assert await self._status(manager, feedback_id) == "handled"

    async def test_crash_after_claim_is_checkpointed(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        manager, feedback_id = await self._manager("crash-model")
        saver = InMemorySaver()
        config: Any = {"configurable": {"thread_id": "crash-model"}}
        faulty = FaultyFeedback(manager)
        first = model(self._respond(fail_first_assessment=True))
        with pytest.raises(LoopEvaluationError):
            await self._agent(first, faulty, saver).ainvoke_loop(
                LoopInvocationRequest(input="Summarize", config=config)
            )
        assert await self._status(manager, feedback_id) == "acknowledged"

        restarted = model(self._respond())
        resumed = FaultyFeedback(manager)
        result = await self._agent(restarted, resumed, saver).aresume(
            ResumeRequest(config=config)
        )
        assert result.text == "summary"
        assert faulty.acknowledged == [feedback_id]
        assert resumed.acknowledged == []
        assert self._applied(first) == 1
        assert self._applied(restarted) == 0
        assert await self._status(manager, feedback_id) == "handled"

    async def test_crash_before_mark_handled(
        self, model: Callable[..., ScriptedChatModel], caplog: pytest.LogCaptureFixture
    ) -> None:
        manager, feedback_id = await self._manager("crash-settle")
        saver = InMemorySaver()
        config: Any = {"configurable": {"thread_id": "crash-settle"}}
        first = model(self._respond())
        answer = await self._agent(
            first, FaultyFeedback(manager, "mark_handled"), saver
        ).ainvoke("Summarize", config)
        assert answer.text == "summary"
        assert self._applied(first) == 1
        assert "handled failed" in caplog.text
        assert await self._status(manager, feedback_id) == "acknowledged"

        restarted = model(self._respond())
        again = await self._agent(restarted, manager, saver).ainvoke(
            "Summarize again", config
        )
        assert again.text == "summary"
        assert self._applied(restarted) == 0
        assert await self._status(manager, feedback_id) == "handled"
