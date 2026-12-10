"""Supervisor: a coordinator delegates to specialist workers until the job is done.

The supervisor makes structured routing decisions (which worker acts next, with
what assignment, or FINISH with the final answer). Workers are tool-capable
agents with their own scope and instructions. `ExecutionLimits.max_handoffs`
bounds the delegations, so a confused coordinator cannot loop forever.
The scripted model delegates to two specialists. A separate run checks that
the routing schema rejects an unavailable worker without starting it.

Run:
    uv run python examples/05_supervisor.py
"""

from _offline import DemoModel, ModelCall, call_tool
from pydantic import ValidationError

from agloom import (
    AgentConfig,
    AgentEvent,
    EventName,
    ExecutionError,
    ExecutionLimits,
    ObservabilityConfig,
    TopologyConfig,
    WorkerSpec,
    create_agent,
)


def main() -> None:
    events: list[AgentEvent] = []
    final = "The project has $750 left and is within budget."
    request_unavailable = False

    def reply(call: ModelCall):
        if "SupervisorRoute" in call.tools:
            if request_unavailable:
                return call_tool("SupervisorRoute", next="auditor")
            if "[writer]" in call.prompt:
                assert f"[writer] {final}" in call.prompt
                return call_tool("SupervisorRoute", next="FINISH", final_answer=final)
            if "[analyst]" in call.prompt:
                return call_tool(
                    "SupervisorRoute", next="writer", assignment="Write the update."
                )
            return call_tool(
                "SupervisorRoute", next="analyst", assignment="Calculate the balance."
            )
        if "You are analyst" in call.system:
            assert "Calculate the balance." in call.prompt
            return "1200 - 450 = $750."
        assert "You are writer" in call.system
        assert "[analyst] 1200 - 450 = $750." in call.prompt
        return final

    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            topology=TopologyConfig(
                pattern="supervisor",
                workers=[
                    WorkerSpec(
                        name="analyst",
                        description=(
                            "Computes budget figures from the numbers provided."
                        ),
                        instructions="Show the arithmetic and state the result.",
                    ),
                    WorkerSpec(
                        name="writer",
                        description="Writes short, plain-language status updates.",
                    ),
                ],
            ),
            limits=ExecutionLimits(max_handoffs=4),
            observability=ObservabilityConfig(observers=[events.append]),
        )
    )
    answer = agent.invoke("Summarize the project: $1200 budget, $450 spent.").text
    assert [
        event.payload["worker"]
        for event in events
        if event.name == EventName.WORKER_COMPLETED
    ] == ["analyst", "writer"]
    assert answer == final
    print(answer)

    events.clear()
    request_unavailable = True
    try:
        agent.invoke("Ask the auditor to verify the estimate.")
    except ExecutionError as error:
        cause = error.__cause__
    else:
        raise AssertionError("an unavailable worker must be rejected")
    assert isinstance(cause, ValidationError)
    assert "auditor" in str(cause)
    assert not any(event.name == EventName.WORKER_STARTED for event in events)


if __name__ == "__main__":
    main()
