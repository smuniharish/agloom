"""Internal helpers: run context, inputs, recursion budgets, and routing middleware."""

from __future__ import annotations

import asyncio
import functools
import pickle
import threading
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from langchain.agents.middleware import AgentMiddleware
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.retrievers import BaseRetriever
from langchain_core.tools import BaseTool, StructuredTool, tool

from agloom import (
    AgentConfig,
    CancellationError,
    CapabilityConfig,
    CapabilityRouteRequest,
    ConfigurationError,
    DefaultCapabilityRouter,
    DefaultLoopEvaluator,
    ExecutionLimits,
    LoopBudgetExceededError,
    LoopConfig,
    RecursionLimitError,
    ResumeRequest,
    TopologyConfig,
    async_only,
    create_agent,
)
from agloom._asynchrony import (
    middleware_runs_only_asynchronously,
    runs_only_asynchronously,
)
from agloom._frozen import FrozenDict, FrozenList, freeze
from agloom._runtime import (
    RunContext,
    ToolBudget,
    ToolUsageLedger,
    configured_run,
    current_run,
    scoped,
    tools_withheld,
    with_run,
    write_stream,
)
from agloom.agent._inputs import answer_message, shape_result
from agloom.agent._recursion import RecursionSession
from agloom.agent.agent import _arguments, _call, _instructed, _last_ai
from agloom.capabilities._middleware import _admit_tool_call, _routed_tools
from agloom.capabilities.providers import MCPCapability
from agloom.loop.runner import _human_feedback
from helpers import ScriptedChatModel, tool_call


def run_context(**changes: Any) -> RunContext:
    changes.setdefault("emit", lambda name, payload: None)
    return RunContext(
        agent_id="a",
        run_id="r",
        cancel_event=threading.Event(),
        **changes,
    )


@tool
def ping() -> str:
    """Ping."""
    return "pong"


class TestRuntime:
    def test_tool_budget(self) -> None:
        budget = ToolBudget(1)
        budget.consume()
        assert budget.used == 1
        with pytest.raises(LoopBudgetExceededError, match="budget of 1"):
            budget.consume()

    @pytest.mark.parametrize("backend", ["memory", "sqlite"])
    def test_tool_usage_ledger_restores_the_highest_count_per_namespace(
        self, backend: str, tmp_path: Any
    ) -> None:
        import sqlite3

        from langgraph.checkpoint.memory import InMemorySaver
        from langgraph.checkpoint.sqlite import SqliteSaver

        connection = sqlite3.connect(tmp_path / "ledger.db", check_same_thread=False)
        saver: Any = InMemorySaver() if backend == "memory" else SqliteSaver(connection)

        def ledger(thread: str, namespace: str) -> ToolUsageLedger:
            return ToolUsageLedger(
                saver,
                {"configurable": {"thread_id": thread, "checkpoint_ns": namespace}},
            )

        first = ledger("t1", "agloom_iteration:a")
        try:
            for count in (2, 11, 3):
                first.record(count)
            assert first.load() == 11
            assert ledger("t1", "agloom_iteration:a").load() == 11
            assert ledger("t1", "agloom_iteration:b").load() == 0
            assert ledger("t2", "agloom_iteration:a").load() == 0
            assert ToolBudget(11, first.load(), first).used == 11
            with pytest.raises(LoopBudgetExceededError):
                ToolBudget(11, first.load(), first).consume()
        finally:
            connection.close()

    async def test_tool_usage_ledger_async_matches_sync(self) -> None:
        from langgraph.checkpoint.memory import InMemorySaver

        saver = InMemorySaver()
        config: Any = {"configurable": {"thread_id": "t", "checkpoint_ns": "it"}}
        ledger = ToolUsageLedger(saver, config)
        assert await ledger.aload() == 0
        budget = ToolBudget(5, await ledger.aload(), ledger)
        budget.consume()
        budget.consume()
        await asyncio.gather(budget.asettle(), budget.asettle())
        assert await ledger.aload() == ledger.load() == 2

    def test_run_context(self) -> None:
        run = run_context()
        run.check_cancelled()
        run.cancel_event.set()
        with pytest.raises(CancellationError):
            run.check_cancelled()
        assert run.derive(depth=2).depth == 2
        assert run.tool_names == frozenset()

    def test_outside_langgraph(self) -> None:
        assert current_run() is None
        assert current_run({"configurable": {}}) is None
        outer = run_context(tool_names=frozenset({"t"}))
        config = with_run({"tags": ["x"]}, outer)
        assert current_run(config) is outer
        assert configured_run(config) is outer
        with tools_withheld():
            assert current_run() is None
        with scoped(outer):
            assert current_run() is outer
            assert configured_run({}) is None
            with tools_withheld():
                withheld = current_run()
                assert withheld is not None
                assert withheld.tool_names == frozenset()
            assert current_run() is outer
        assert current_run() is None
        write_stream({"ignored": True})


class TestInputs:
    def test_answer_and_shape(self) -> None:
        message = AIMessage(content="a")
        assert answer_message(message) is message
        assert answer_message(HumanMessage(content="h")).text == "h"
        assert answer_message(None).text == ""
        assert answer_message(3).text == "3"
        shaped = shape_result(AIMessage(content="done"), {"task": "t", "k": 1}, True)
        assert shaped["k"] == 1
        assert [m.text for m in shaped["messages"]] == ["t", "done"]

    def test_agent_helpers(self) -> None:
        assert _last_ai({"messages": [HumanMessage(content="x")]}).text == ""
        assert _last_ai("plain").text == ""
        assert _arguments(None) == {}
        assert _arguments({"a": 1}) == {"a": 1}
        assert _arguments(5) == {"input": 5}
        assert _instructed({"other": 1}, "rules") == {"other": 1}
        assert _instructed({"input": "q"}, "rules") == {"input": "q\n\nrules"}
        unconvertible = [object()]
        assert _instructed(unconvertible, "rules") is unconvertible
        assert _instructed("q", None) == "q"
        loop = asyncio.new_event_loop()
        try:
            future = loop.create_future()
            with pytest.raises(Exception, match="asynchronous"):
                _call(lambda value: future, None)
        finally:
            loop.close()


class TestWorkerLifecycle:
    """AG-24: the worker deadline is authoritative in sync and async execution."""

    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        import agloom._runtime as runtime_module
        import agloom.topology._shared as shared

        now = [100.0]
        fake = SimpleNamespace(monotonic=lambda: now[0])
        monkeypatch.setattr(runtime_module, "time", fake)
        monkeypatch.setattr(shared, "time", fake)
        return now

    @staticmethod
    def worker(
        body: Callable[[Any], Any], events: list[tuple[str, dict[str, Any]]]
    ) -> tuple[Any, Any]:
        from langchain_core.runnables import RunnableLambda

        from agloom.topology._shared import node

        run = run_context(
            worker_timeout=1.0,
            emit=lambda name, payload: events.append((name, payload)),
        )
        graph_node = node(
            "researcher",
            lambda state: state,
            RunnableLambda(body),
            lambda state, result: {"result": result},
            worker="researcher",
            topology="supervisor",
        )
        return graph_node, with_run(None, run)

    @staticmethod
    def names(events: list[tuple[str, dict[str, Any]]]) -> list[str]:
        return [str(name) for name, _ in events]

    def test_sync_result_after_the_deadline_is_a_timeout(
        self, clock: list[float]
    ) -> None:
        from agloom import WorkerTimeoutError
        from agloom.observability.events import EventName

        events: list[tuple[str, dict[str, Any]]] = []
        side_effects: list[str] = []

        def late(state: Any) -> str:
            clock[0] += 5
            side_effects.append("ran")
            return "late answer"

        graph_node, config = self.worker(late, events)
        with pytest.raises(WorkerTimeoutError, match="researcher") as raised:
            graph_node.invoke({}, config)
        assert raised.value.__cause__ is None
        assert self.names(events) == [
            EventName.WORKER_STARTED,
            EventName.WORKER_TIMED_OUT,
        ]
        assert side_effects == ["ran"]

    def test_sync_failure_after_the_deadline_keeps_its_cause(
        self, clock: list[float]
    ) -> None:
        from agloom import WorkerTimeoutError
        from agloom.observability.events import EventName

        events: list[tuple[str, dict[str, Any]]] = []
        original = ValueError("tool broke late")

        def broken(state: Any) -> str:
            clock[0] += 5
            raise original

        graph_node, config = self.worker(broken, events)
        with pytest.raises(WorkerTimeoutError) as raised:
            graph_node.invoke({}, config)
        assert raised.value.__cause__ is original
        assert self.names(events) == [
            EventName.WORKER_STARTED,
            EventName.WORKER_TIMED_OUT,
        ]

    def test_timeouts_raised_by_the_worker_are_reported_once(
        self, clock: list[float]
    ) -> None:
        from agloom import WorkerTimeoutError
        from agloom.observability.events import EventName

        events: list[tuple[str, dict[str, Any]]] = []
        own = WorkerTimeoutError("nested check")

        def checked(state: Any) -> str:
            clock[0] += 5
            raise own

        graph_node, config = self.worker(checked, events)
        with pytest.raises(WorkerTimeoutError) as raised:
            graph_node.invoke({}, config)
        assert raised.value is own
        assert self.names(events).count(EventName.WORKER_TIMED_OUT) == 1

    def test_in_time_results_and_failures_are_reported_normally(
        self, clock: list[float]
    ) -> None:
        from agloom.observability.events import EventName

        events: list[tuple[str, dict[str, Any]]] = []
        graph_node, config = self.worker(lambda state: "ok", events)
        assert graph_node.invoke({}, config) == {"result": "ok"}
        assert self.names(events) == [
            EventName.WORKER_STARTED,
            EventName.WORKER_COMPLETED,
        ]
        failures: list[tuple[str, dict[str, Any]]] = []

        def broken(state: Any) -> str:
            raise ValueError("fast failure")

        graph_node, config = self.worker(broken, failures)
        with pytest.raises(ValueError, match="fast failure"):
            graph_node.invoke({}, config)
        assert self.names(failures) == [
            EventName.WORKER_STARTED,
            EventName.WORKER_FAILED,
        ]

    @pytest.mark.parametrize("check_boundary", [False, True])
    async def test_async_worker_rejects_late_results_or_further_work(
        self, clock: list[float], check_boundary: bool
    ) -> None:
        from langchain_core.runnables import RunnableLambda

        from agloom import WorkerTimeoutError
        from agloom.observability.events import EventName
        from agloom.topology._shared import ensure_active, node

        events: list[tuple[str, dict[str, Any]]] = []
        side_effects: list[str] = []

        async def late(state: Any) -> str:
            clock[0] += 5
            if check_boundary:
                ensure_active(None)
                side_effects.append("ran")
            return "late answer"

        run = run_context(
            worker_timeout=1.0,
            emit=lambda name, payload: events.append((name, payload)),
        )
        graph_node = node(
            "researcher",
            lambda state: state,
            RunnableLambda(lambda state: "sync", afunc=late),
            lambda state, result: {"result": result},
            worker="researcher",
        )
        with pytest.raises(WorkerTimeoutError):
            await graph_node.ainvoke({}, with_run(None, run))
        assert side_effects == []
        assert self.names(events) == [
            EventName.WORKER_STARTED,
            EventName.WORKER_TIMED_OUT,
        ]


class TestRecursionSession:
    def test_depth_children_and_deadline(self) -> None:
        session = RecursionSession(ExecutionLimits(max_depth=1, max_children=1))
        with pytest.raises(RecursionLimitError, match="depth limit"):
            session.admit(2)
        session.admit(1)
        with pytest.raises(RecursionLimitError, match="child limit"):
            session.admit(1)
        quick = RecursionSession(ExecutionLimits(max_depth=1, max_execution_time=0.01))
        time.sleep(0.1)
        quick.check()
        quick.admit(1)
        time.sleep(0.1)
        with pytest.raises(RecursionLimitError, match="time limit"):
            quick.check()


class TestRoutingMiddleware:
    def test_agents_outside_agloom_runs_are_unrestricted(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        from agloom import TopologyBuildContext
        from agloom.capabilities._middleware import ToolRoutingMiddleware

        scripted = model(
            lambda call: "done" if call.last.type == "tool" else tool_call("ping", {})
        )
        context = TopologyBuildContext(
            model=scripted,
            tools=(ping,),
            middleware=(ToolRoutingMiddleware(),),
            workers=(),
            stages=(),
            system_prompt=None,
            limits=ExecutionLimits(),
            max_reflections=1,
        )
        agent = context.agent("Use tools.", name="raw")
        result = agent.invoke({"messages": [HumanMessage(content="go")]})
        assert result["messages"][-1].text == "done"
        assert scripted.calls[0].tools == ("ping",)
        result = asyncio.run(agent.ainvoke({"messages": [HumanMessage(content="go")]}))
        assert result["messages"][-1].text == "done"

    def test_routing_helpers(self) -> None:
        builtin = {"type": "web_search"}
        request = SimpleNamespace(tools=[builtin, ping])
        assert _routed_tools(request, run_context()) == [builtin]  # type: ignore[arg-type]
        offered = run_context(tool_names=frozenset({"ping"}))
        assert _routed_tools(request, offered) == [builtin, ping]  # type: ignore[arg-type]
        assert _routed_tools(request, offered.without_tools()) == []  # type: ignore[arg-type]
        call = SimpleNamespace(
            runtime=SimpleNamespace(config=with_run({}, run_context())),
            tool_call={"name": "external", "id": "1"},
            tool=None,
        )
        assert _admit_tool_call(call) == (call, None)  # type: ignore[arg-type]


async def test_withheld_tools_are_rejected_asynchronously(
    model: Callable[..., ScriptedChatModel],
) -> None:
    from langchain.agents.middleware import TodoListMiddleware

    from helpers import analysis

    def respond(call: Any) -> Any:
        if call.wants("TaskAnalysis"):
            return analysis()
        if call.last.type == "tool":
            return call.last.text
        return tool_call("write_todos", {"todos": []})

    agent = create_agent(
        AgentConfig(model=model(respond), middleware=[TodoListMiddleware()])
    )
    answer = await agent.ainvoke("Hi")
    assert "not available" in answer.text


def test_human_feedback_shapes() -> None:
    assert _human_feedback("Use units.") == ["Use units."]
    assert _human_feedback("  ") == []
    assert _human_feedback({"feedback": "one"}) == ["one"]
    assert _human_feedback({"feedback": " "}) == []
    assert _human_feedback({"feedback": ["a", " ", 2]}) == ["a", "2"]
    assert _human_feedback({"other": 1}) == []
    assert _human_feedback(True) == []


def test_loop_graphs_require_an_agent_run(
    model: Callable[..., ScriptedChatModel],
) -> None:
    agent = create_agent(
        AgentConfig(model=model(None, "x"), topology=TopologyConfig(pattern="pipeline"))
    )
    with pytest.raises(ConfigurationError, match="through an Agloom agent"):
        agent._runner.graph.invoke(
            {"task": "t", "messages": [HumanMessage(content="t")]}
        )


async def _acount(text: str) -> str:
    return text


def _count(text: str) -> str:
    return text


class _SyncTool(BaseTool):
    name: str = "sync_tool"
    description: str = "Runs synchronously."

    def _run(self, text: str) -> str:
        return text


class _Invocable:
    def invoke(self, value: Any) -> Any:
        return value


class _DeclaredInvocable:
    @async_only
    def invoke(self, value: Any) -> Any:
        raise AssertionError("never called")

    async def ainvoke(self, value: Any) -> Any:
        return value


class _AsyncOnlyInvocable:
    async def ainvoke(self, value: Any) -> Any:
        return value


class _AsyncCallable:
    async def __call__(self, value: Any) -> Any:
        return value


def _structured(func: Any, coroutine: Any) -> StructuredTool:
    return StructuredTool.from_function(
        func=func, coroutine=coroutine, name="t", description="t."
    )


class _AsyncHookMiddleware(AgentMiddleware):
    async def abefore_model(self, state: Any, runtime: Any) -> None:
        return None


class _BothHooksMiddleware(_AsyncHookMiddleware):
    def before_model(self, state: Any, runtime: Any) -> None:
        return None


class _SyncHookMiddleware(AgentMiddleware):
    def before_model(self, state: Any, runtime: Any) -> None:
        return None


@async_only
class _AsyncRetriever(BaseRetriever):
    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        raise AssertionError("never called")


class _AsyncEvaluator(DefaultLoopEvaluator):
    @async_only
    def evaluate(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("never called")


class TestAsyncOnly:
    """AG-19 and AG-33: async-only detection and synchronous preflight."""

    @pytest.mark.parametrize(
        ("capability", "expected"),
        [
            (ping, False),
            (_structured(_count, _acount), False),
            (_structured(None, _acount), True),
            (_structured(async_only(lambda text: text), _acount), True),
            (_SyncTool(), False),
            (_Invocable(), False),
            (_DeclaredInvocable(), True),
            (_AsyncOnlyInvocable(), True),
            (_count, False),
            (_acount, True),
            (functools.partial(_acount), True),
            (functools.wraps(_acount)(lambda text: text), True),
            (_AsyncCallable(), True),
            (object(), False),
            (
                MCPCapability(runtime=None, capability_id="c", capability_type="tool"),
                True,
            ),
        ],
    )
    def test_detects_every_capability_form(
        self, capability: Any, expected: bool
    ) -> None:
        assert runs_only_asynchronously(capability) is expected

    def test_declaration_rejects_targets_without_attributes(self) -> None:
        with pytest.raises(ConfigurationError, match="decorate its function"):
            async_only(_Invocable().invoke)

    def test_unwrapping_stops_at_sync_targets_and_endless_chains(self) -> None:
        class Endless:
            @property
            def __wrapped__(self) -> Endless:
                return Endless()

            def __call__(self) -> None:
                return None

        assert runs_only_asynchronously(functools.partial(_count)) is False
        assert (
            runs_only_asynchronously(functools.partial(async_only(lambda: None)))
            is True
        )
        assert runs_only_asynchronously(Endless()) is False
        assert runs_only_asynchronously(functools.partial(Endless())) is False

    def test_frozen_contracts_pickle_and_freeze_idempotently(self) -> None:
        frozen = freeze({"items": [1, {"tags": {"a"}}]})
        assert freeze(frozen) is frozen
        assert frozen["items"][1]["tags"] == frozenset({"a"})
        copied = pickle.loads(pickle.dumps(frozen))
        assert copied == frozen
        assert isinstance(copied, FrozenDict)
        assert isinstance(copied["items"], FrozenList)
        with pytest.raises(TypeError, match="FrozenList is immutable"):
            copied["items"].append(2)

    @pytest.mark.parametrize(
        ("middleware", "expected"),
        [
            (_AsyncHookMiddleware(), True),
            (_BothHooksMiddleware(), False),
            (_SyncHookMiddleware(), False),
            (async_only(type("_Declared", (_SyncHookMiddleware,), {}))(), True),
        ],
    )
    def test_detects_async_only_middleware(
        self, middleware: AgentMiddleware, expected: bool
    ) -> None:
        assert middleware_runs_only_asynchronously(middleware) is expected

    @pytest.mark.parametrize(
        ("config", "label"),
        [
            (
                {"middleware": (_AsyncHookMiddleware(),)},
                "middleware _AsyncHookMiddleware",
            ),
            (
                {
                    "capabilities": CapabilityConfig(
                        router=DefaultCapabilityRouter(retriever=_AsyncRetriever())
                    )
                },
                "router",
            ),
            ({"loop": LoopConfig(evaluator=_AsyncEvaluator())}, "loop evaluator"),
            ({"tools": (_structured(None, _acount),)}, "tool 't'"),
        ],
    )
    def test_sync_apis_reject_async_only_components_before_any_work(
        self, config: dict[str, Any], label: str
    ) -> None:
        model = ScriptedChatModel(queue=["answer"])
        agent = create_agent(AgentConfig(model=model, **config))
        for start in (
            lambda: agent.invoke("task"),
            lambda: next(iter(agent.stream("task"))),
            lambda: agent.resume(
                ResumeRequest(config={"configurable": {"thread_id": "t"}})
            ),
        ):
            with pytest.raises(ConfigurationError, match=label) as raised:
                start()
            assert "ainvoke" in str(raised.value)
        assert model.calls == []

    def test_sync_routing_rejects_an_async_only_router(self) -> None:
        router = DefaultCapabilityRouter(retriever=_AsyncRetriever())
        assert router.synchronous is False
        assert DefaultCapabilityRouter().synchronous is True
        agent = create_agent(
            AgentConfig(
                model=ScriptedChatModel(queue=["a"]),
                capabilities=CapabilityConfig(router=router),
            )
        )
        with pytest.raises(ConfigurationError, match="aroute_capabilities"):
            agent.route_capabilities(CapabilityRouteRequest(task="task"))
