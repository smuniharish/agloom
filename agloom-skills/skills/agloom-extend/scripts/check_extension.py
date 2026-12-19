#!/usr/bin/env python3
"""Check that an Agloom extension keeps the promises Agloom relies on.

Loads `module:factory`, calls the factory with no arguments, and runs the
checks for the kind of extension it returns:

- an `Observer` subclass;
- a loop evaluator (an object with `evaluate`, optionally `aevaluate`);
- a `CapabilityFilter` subclass.

Everything runs offline with a scripted chat model.

Usage:
    python scripts/check_extension.py observer_template:AuditTrailObserver --path assets
    python scripts/check_extension.py my_package.evaluators:make_evaluator --json

Exit codes: 0 when every promise holds, 1 when one is broken, 2 when the
factory cannot be loaded or returns an unsupported object.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agloom import CapabilityRouteRequest, LoopInvocationRequest

Promise = tuple[str, Callable[[Any], None]]


def _model(answers: list[Any]) -> Any:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_core.utils.function_calling import convert_to_openai_tool

    class Scripted(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "check-extension"

        def _generate(
            self,
            messages: Any,
            stop: Any = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            message = (
                answer if isinstance(answer, AIMessage) else AIMessage(content=answer)
            )
            return ChatResult(generations=[ChatGeneration(message=message)])

        def bind_tools(
            self, tools: Any, *, tool_choice: Any = None, **kwargs: Any
        ) -> Any:
            return self.bind(
                tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs
            )

    return Scripted()


def lookup_order(order_id: str) -> str:
    """Look up an order."""
    return f"{order_id}: delivered"


# Observer promises.


def observer_is_an_observer(candidate: Any) -> None:
    from agloom import Observer

    assert isinstance(candidate, Observer), (
        "the object does not subclass agloom.Observer"
    )


def observer_accepts_every_event(candidate: Any) -> None:
    from agloom import AgentEvent, EventName

    for name in EventName:
        candidate.on_event(
            AgentEvent(name=name, agent_id="check", run_id="run-1", topology="react")
        )


def observer_callback_handlers_are_langchain_handlers(candidate: Any) -> None:
    from langchain_core.callbacks import BaseCallbackHandler

    handlers = candidate.callback_handlers
    assert isinstance(handlers, tuple), "callback_handlers must be a tuple"
    assert all(isinstance(handler, BaseCallbackHandler) for handler in handlers), (
        "callback_handlers must contain LangChain callback handlers"
    )


def observer_sees_a_run_in_order(candidate: Any) -> None:
    from agloom import (
        AgentConfig,
        EventName,
        ObservabilityConfig,
        TopologyConfig,
        create_agent,
    )

    seen: list[str] = []
    errors: list[BaseException] = []
    original = candidate.on_event

    def spy(event: Any) -> None:
        seen.append(str(event.name))
        try:
            original(event)
        except Exception as error:
            errors.append(error)

    candidate.on_event = spy
    try:
        create_agent(
            AgentConfig(
                model=_model(["done"]),
                topology=TopologyConfig(pattern="react"),
                observability=ObservabilityConfig(observers=[candidate]),
            )
        ).invoke("check")
    finally:
        del candidate.on_event
    assert not errors, f"on_event raised {errors[0]!r} during a run"
    started, completed = (
        str(EventName.EXECUTION_STARTED),
        str(EventName.EXECUTION_COMPLETED),
    )
    assert started in seen, "the run's start was not delivered"
    assert completed in seen, "the run's completion was not delivered"
    assert seen.index(started) < seen.index(completed)


def observer_flush_and_shutdown_are_idempotent(candidate: Any) -> None:
    candidate.flush()
    candidate.shutdown()
    candidate.shutdown()


OBSERVER: list[Promise] = [
    ("is an agloom.Observer", observer_is_an_observer),
    ("accepts every event name without raising", observer_accepts_every_event),
    (
        "contributes only LangChain callback handlers",
        observer_callback_handlers_are_langchain_handlers,
    ),
    (
        "sees a run start before it completes, without raising",
        observer_sees_a_run_in_order,
    ),
    (
        "flushes and shuts down more than once",
        observer_flush_and_shutdown_are_idempotent,
    ),
]


# Loop evaluator promises.


def _loop_inputs(success: bool) -> tuple[Any, Any, Any]:
    from langchain_core.messages import AIMessage

    from agloom import LoopBudget, LoopObservation, LoopPolicy, LoopState

    policy = LoopPolicy(max_iterations=3)
    state = LoopState(
        loop_id="check",
        objective="Report the order status.",
        budget=LoopBudget.from_policy(policy),
    )
    if success:
        observation = LoopObservation(
            iteration=1,
            success=True,
            result=AIMessage(content="A-1 delivered"),
            result_fingerprint="a1",
        )
    else:
        observation = LoopObservation(
            iteration=1,
            success=False,
            result_fingerprint="",
            error_type="TimeoutError",
            error_message="the tool timed out",
            retryable=True,
        )
    return state, observation, policy


def evaluator_has_evaluate(candidate: Any) -> None:
    assert callable(getattr(candidate, "evaluate", None)), (
        "the object has no evaluate method"
    )


def evaluator_evaluates_a_success(candidate: Any) -> None:
    from agloom import LoopEvaluation

    assert isinstance(candidate.evaluate(*_loop_inputs(True)), LoopEvaluation)


def evaluator_evaluates_a_failure(candidate: Any) -> None:
    from agloom import LoopEvaluation

    assert isinstance(candidate.evaluate(*_loop_inputs(False)), LoopEvaluation)


def evaluator_is_deterministic(candidate: Any) -> None:
    first = candidate.evaluate(*_loop_inputs(True))
    second = candidate.evaluate(*_loop_inputs(True))
    assert first == second, "the same inputs gave different evaluations"


def evaluator_async_agrees(candidate: Any) -> None:
    asynchronous = getattr(candidate, "aevaluate", None)
    if asynchronous is None:
        return
    inputs = _loop_inputs(True)
    assert asyncio.run(asynchronous(*inputs)) == candidate.evaluate(*inputs), (
        "aevaluate and evaluate disagree"
    )


def evaluator_drives_a_loop(candidate: Any) -> None:
    from agloom import (
        AgentConfig,
        LoopConfig,
        LoopPolicy,
        TopologyConfig,
        create_agent,
    )

    agent = create_agent(
        AgentConfig(
            model=_model(["A-1 delivered"]),
            topology=TopologyConfig(pattern="react"),
            loop=LoopConfig(policy=LoopPolicy(max_iterations=2), evaluator=candidate),
        )
    )
    state = agent.invoke_loop(
        LoopInvocationRequest(input="Report the order status.")
    ).state
    assert state.termination_reason is not None, "the loop did not terminate"


EVALUATOR: list[Promise] = [
    ("has an evaluate method", evaluator_has_evaluate),
    ("evaluates a successful iteration", evaluator_evaluates_a_success),
    ("evaluates a failed iteration", evaluator_evaluates_a_failure),
    ("is deterministic for the same inputs", evaluator_is_deterministic),
    ("agrees with itself in aevaluate, when defined", evaluator_async_agrees),
    ("drives a loop to termination", evaluator_drives_a_loop),
]


# Capability filter promises.


def _descriptor() -> Any:
    from agloom import CapabilityDescriptor, CapabilityKind

    return CapabilityDescriptor(
        name="lookup_order",
        description="Look up an order.",
        kind=CapabilityKind.TOOL,
        value=lookup_order,
    )


def filter_is_a_filter(candidate: Any) -> None:
    from agloom import CapabilityFilter

    assert isinstance(candidate, CapabilityFilter), (
        "the object does not subclass agloom.CapabilityFilter"
    )


def filter_returns_a_bool(candidate: Any) -> None:
    assert isinstance(candidate.allows("Where is A-1?", _descriptor()), bool), (
        "allows must return a bool"
    )


def filter_is_deterministic(candidate: Any) -> None:
    first = candidate.allows("Where is A-1?", _descriptor())
    assert candidate.allows("Where is A-1?", _descriptor()) == first


def filter_routes_requests(candidate: Any) -> None:
    from agloom import (
        AgentConfig,
        CapabilityConfig,
        DefaultCapabilityRouter,
        create_agent,
    )

    agent = create_agent(
        AgentConfig(
            model=_model(["done"]),
            tools=[lookup_order],
            capabilities=CapabilityConfig(
                router=DefaultCapabilityRouter(capability_filter=candidate)
            ),
        )
    )
    agent.route_capabilities(CapabilityRouteRequest(task="Where is order A-1?"))


FILTER: list[Promise] = [
    ("is an agloom.CapabilityFilter", filter_is_a_filter),
    ("returns a bool from allows", filter_returns_a_bool),
    ("is deterministic for the same inputs", filter_is_deterministic),
    ("routes a request inside an agent", filter_routes_requests),
]


def load(target: str, path: Path | None) -> Any:
    module_name, _, attribute = target.partition(":")
    if not module_name or not attribute:
        raise ValueError("expected module:factory")
    if path is not None:
        sys.path.insert(0, str(path.resolve()))
    factory = getattr(importlib.import_module(module_name), attribute)
    return factory()


def promises_for(candidate: Any) -> tuple[str, list[Promise]]:
    from agloom import CapabilityFilter, Observer

    if isinstance(candidate, Observer):
        return "observer", OBSERVER
    if isinstance(candidate, CapabilityFilter):
        return "capability filter", FILTER
    if callable(getattr(candidate, "evaluate", None)):
        return "loop evaluator", EVALUATOR
    raise TypeError("expected an Observer, a CapabilityFilter, or a loop evaluator")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("factory", help="module:factory returning the extension")
    parser.add_argument("--path", type=Path, help="directory to import the module from")
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    arguments = parser.parse_args(argv)
    try:
        kind, promises = promises_for(load(arguments.factory, arguments.path))
    except Exception as error:
        print(
            f"cannot load {arguments.factory}: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        return 2

    results = []
    for description, check in promises:
        try:
            # A fresh instance per promise keeps one check's state out of the next.
            check(load(arguments.factory, None))
        except Exception as error:
            results.append(
                {
                    "promise": check.__name__,
                    "description": description,
                    "ok": False,
                    "error": f"{type(error).__name__}: {error}",
                }
            )
        else:
            results.append(
                {
                    "promise": check.__name__,
                    "description": description,
                    "ok": True,
                    "error": None,
                }
            )
    broken = sum(not result["ok"] for result in results)
    summary = (
        f"All {len(results)} promises hold."
        if not broken
        else f"{broken} of {len(results)} promises broken."
    )
    if arguments.json:
        print(
            json.dumps(
                {
                    "ok": not broken,
                    "kind": kind,
                    "summary": summary,
                    "results": results,
                },
                indent=2,
            )
        )
    else:
        print(f"Checking an {kind}." if kind[0] in "aeiou" else f"Checking a {kind}.")
        for result in results:
            status = "PASS" if result["ok"] else "FAIL"
            suffix = f": {result['error']}" if result["error"] else ""
            print(f"{status}  {result['promise']}{suffix}")
        print(summary)
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
