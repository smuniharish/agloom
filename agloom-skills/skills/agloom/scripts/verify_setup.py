#!/usr/bin/env python3
"""Check that this Python environment can run Agloom as the agloom skill expects.

Runs offline: no model provider, network, or credentials. It checks the Python
version, the installed agloom release, the version range of every core
dependency, and three behaviors with a scripted chat model:

- a ReAct run that calls a tool and answers;
- a policy that allows a tool call and denies one no rule allows;
- a loop that stops when the objective is satisfied.

Usage:
    python scripts/verify_setup.py          # human-readable report
    python scripts/verify_setup.py --json   # one JSON object

Exit codes: 0 when every check passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Callable
from importlib import metadata
from pathlib import Path
from typing import Any

from agloom import CapabilityExecutionRequest, LoopInvocationRequest

SKILL_MAJOR = 3
MINIMUM_PYTHON = (3, 12)
# Core dependency ranges of the agloom release this skill describes.
REQUIRED: dict[str, tuple[tuple[int, ...], tuple[int, ...]]] = {
    "agentbarrier": ((1, 1, 0), (2,)),
    "a2a-sdk": ((1, 4, 0), (2,)),
    "agskillmanager": ((3, 0, 1), (4,)),
    "agxai": ((2, 0, 2), (3,)),
    "behaviorweave": ((1, 3, 0), (2,)),
    "contextsage": ((2, 0, 2), (3,)),
    "feedback-manager": ((0, 4, 0), (0, 5)),
    "isolattice": ((0, 3, 1), (0, 4)),
    "jsonschema": ((4, 26, 0), (5,)),
    "langchain": ((1, 7, 0), (2,)),
    "langchain-core": ((1, 9, 5), (2,)),
    "langgraph": ((1, 3, 3), (2,)),
    "mcp-capability-router": ((3, 0, 1), (4,)),
    "opentelemetry-api": ((1, 45, 3), (2,)),
    "opentelemetry-exporter-otlp-proto-grpc": ((1, 45, 3), (2,)),
    "opentelemetry-sdk": ((1, 45, 3), (2,)),
    "parsefabric": ((2, 0, 0), (3,)),
    "protobuf": ((7, 36, 2), (8,)),
    "pydantic": ((2, 14, 4), (3,)),
    "refresh-engine": ((3, 0, 0), (4,)),
    "resourcera": ((0, 5, 0), (0, 6)),
    "retrievalloom": ((1, 0, 0), (2,)),
    "structlog": ((26, 1, 0), (27,)),
    "sufficiency-engine": ((2, 0, 1), (3,)),
    "xstructured": ((1, 0, 2), (2,)),
}

PASS, FAIL = "PASS", "FAIL"
Check = dict[str, str]


def _release(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for part in version.split("."):
        digits = "".join(character for character in part if character.isdigit())
        if not digits or digits != part:
            if digits and part.startswith(digits):
                parts.append(int(digits))
            break
        parts.append(int(digits))
    return tuple(parts)


def _text(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


def check_python() -> Check:
    current = sys.version_info[:3]
    ok = current >= MINIMUM_PYTHON
    return {
        "status": PASS if ok else FAIL,
        "name": "python",
        "detail": (
            f"Python {_text(current)} ({_text(MINIMUM_PYTHON)} or newer required)"
        ),
    }


def check_agloom() -> Check:
    try:
        version = metadata.version("agloom")
    except metadata.PackageNotFoundError:
        return {"status": FAIL, "name": "agloom", "detail": "agloom is not installed"}
    ok = _release(version)[:1] == (SKILL_MAJOR,)
    return {
        "status": PASS if ok else FAIL,
        "name": "agloom",
        "detail": f"agloom {version} ({SKILL_MAJOR}.x expected by this skill)",
    }


def check_dependencies() -> list[Check]:
    checks = []
    for name, (low, high) in REQUIRED.items():
        wanted = f">={_text(low)},<{_text(high)}"
        try:
            version = metadata.version(name)
        except metadata.PackageNotFoundError:
            checks.append(
                {
                    "status": FAIL,
                    "name": name,
                    "detail": f"{name} is not installed ({wanted})",
                }
            )
            continue
        ok = low <= _release(version) < high
        checks.append(
            {
                "status": PASS if ok else FAIL,
                "name": name,
                "detail": f"{name} {version} ({wanted})",
            }
        )
    return checks


def _scripted_model(respond: Callable[[list[Any]], Any]) -> Any:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_core.utils.function_calling import convert_to_openai_tool

    class Scripted(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "verify-setup"

        def _generate(
            self,
            messages: list[Any],
            stop: Any = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            message = respond(messages)
            if not isinstance(message, AIMessage):
                message = AIMessage(content=message)
            return ChatResult(generations=[ChatGeneration(message=message)])

        def bind_tools(
            self, tools: Any, *, tool_choice: Any = None, **kwargs: Any
        ) -> Any:
            return self.bind(
                tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs
            )

    return Scripted()


def _calls_then_answers(tool: str, args: dict[str, Any]) -> Callable[[list[Any]], Any]:
    from langchain_core.messages import AIMessage

    def respond(messages: list[Any]) -> Any:
        if messages[-1].type == "tool":
            return f"Done: {messages[-1].text}"
        return AIMessage(
            content="", tool_calls=[{"name": tool, "args": args, "id": "call_1"}]
        )

    return respond


def check_react_run() -> Check:
    from agloom import (
        AgentConfig,
        EventName,
        ObservabilityConfig,
        TopologyConfig,
        create_agent,
    )

    def order_status(order_id: str) -> str:
        """Return the delivery status of an order."""
        return f"{order_id} shipped"

    names: list[str] = []
    agent = create_agent(
        AgentConfig(
            model=_scripted_model(
                _calls_then_answers("order_status", {"order_id": "A-1"})
            ),
            tools=[order_status],
            topology=TopologyConfig(pattern="react"),
            observability=ObservabilityConfig(
                observers=[lambda event: names.append(str(event.name))]
            ),
        )
    )
    answer = agent.invoke("Where is order A-1?")
    ok = (
        answer.text == "Done: A-1 shipped" and str(EventName.TOPOLOGY_SELECTED) in names
    )
    return {
        "status": PASS if ok else FAIL,
        "name": "react run",
        "detail": f"ReAct called the tool and answered {answer.text!r}",
    }


def check_policy() -> Check:
    from agentbarrier.runtime import (
        ArgumentCondition,
        ConditionOperator,
        PolicyEffect,
        PolicyRule,
        RuntimePolicy,
        SQLiteRuntimeStore,
    )

    from agloom import (
        AgentConfig,
        PolicyManager,
        PolicyViolationError,
        TopologyConfig,
        create_agent,
    )

    def lookup_order(order_id: str) -> str:
        """Look up an order."""
        return order_id

    with tempfile.TemporaryDirectory() as folder:
        store = SQLiteRuntimeStore(str(Path(folder) / "barrier.db"))
        try:
            policy = PolicyManager(
                policy=RuntimePolicy(
                    version="verify",
                    rules=(
                        PolicyRule(
                            "allow order A-1",
                            PolicyEffect.ALLOW,
                            tool="lookup_order",
                            conditions=(
                                ArgumentCondition(
                                    "order_id", ConditionOperator.EQ, "A-1"
                                ),
                            ),
                        ),
                    ),
                ),
                store=store,
            )
            agent = create_agent(
                AgentConfig(
                    model=_scripted_model(lambda _: "unused"),
                    tools=[lookup_order],
                    policy=policy,
                    topology=TopologyConfig(pattern="react"),
                )
            )
            allowed = (
                agent.execute_capability(
                    CapabilityExecutionRequest(
                        name="lookup_order", input={"order_id": "A-1"}
                    )
                )
                == "A-1"
            )
            try:
                agent.execute_capability(
                    CapabilityExecutionRequest(
                        name="lookup_order", input={"order_id": "B-2"}
                    )
                )
                denied = False
            except PolicyViolationError:
                denied = True
        finally:
            store.close()
    ok = allowed and denied
    return {
        "status": PASS if ok else FAIL,
        "name": "policy",
        "detail": "an allowed tool call ran and a call no rule allows was denied",
    }


def check_loop() -> Check:
    from langchain_core.messages import AIMessage

    from agloom import (
        AgentConfig,
        DefaultLoopEvaluator,
        LoopConfig,
        LoopPolicy,
        LoopTerminationReason,
        TopologyConfig,
        create_agent,
    )

    # The answer reports its own completion signal, as a validating tool would.
    done = AIMessage(
        content="The report is complete.",
        additional_kwargs={"loop": {"objective_complete": True}},
    )
    agent = create_agent(
        AgentConfig(
            model=_scripted_model(lambda _: done),
            topology=TopologyConfig(pattern="react"),
            loop=LoopConfig(
                policy=LoopPolicy(max_iterations=3), evaluator=DefaultLoopEvaluator()
            ),
        )
    )
    state = agent.invoke_loop(LoopInvocationRequest(input="Write the report")).state
    ok = (
        state.termination_reason is LoopTerminationReason.OBJECTIVE_SATISFIED
        and state.iteration == 1
    )
    return {
        "status": PASS if ok else FAIL,
        "name": "loop",
        "detail": (
            f"the loop stopped with {state.termination_reason} "
            f"after {state.iteration} iteration(s)"
        ),
    }


def run_checks() -> list[Check]:
    checks = [check_python(), check_agloom(), *check_dependencies()]
    if any(check["status"] == FAIL for check in checks):
        return checks
    for behavior in (check_react_run, check_policy, check_loop):
        try:
            checks.append(behavior())
        except Exception as error:
            checks.append(
                {
                    "status": FAIL,
                    "name": behavior.__name__.removeprefix("check_"),
                    "detail": f"{type(error).__name__}: {error}",
                }
            )
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    arguments = parser.parse_args(argv)
    checks = run_checks()
    failed = sum(check["status"] == FAIL for check in checks)
    summary = "All checks passed." if not failed else f"{failed} check(s) failed."
    if arguments.json:
        print(
            json.dumps(
                {"ok": not failed, "summary": summary, "checks": checks}, indent=2
            )
        )
    else:
        for check in checks:
            print(f"{check['status']}  {check['detail']}")
        print(summary)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
