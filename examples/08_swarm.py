"""Swarm: peers hand control to each other without a central coordinator.

Each peer contributes within its scope and makes a structured handoff decision:
the peer that continues, or STOP with the final answer. The first worker
starts; `ExecutionLimits.max_handoffs` bounds the conversation.
Scripted peer decisions make the handoff and its input visible without a model.

Run:
    uv run python examples/08_swarm.py
"""

from _offline import DemoModel, ModelCall, call_tool

from agloom import (
    AgentConfig,
    AgentEvent,
    EventName,
    ExecutionLimits,
    ObservabilityConfig,
    TopologyConfig,
    WorkerSpec,
    create_agent,
)


def main() -> None:
    events: list[AgentEvent] = []
    calculation = "(392 - 32) * 5 / 9 = 200"
    verified = f"{calculation}. Verified: 392 F equals 200 C."

    def reply(call: ModelCall):
        assert "SwarmTurn" in call.tools
        if "You are converter" in call.system:
            return call_tool("SwarmTurn", contribution=calculation, next="reviewer")
        assert "You are reviewer" in call.system
        assert f"[converter] {calculation}" in call.prompt
        assert (392 - 32) * 5 // 9 == 200
        return call_tool(
            "SwarmTurn",
            contribution="The arithmetic is correct.",
            next="STOP",
            final_answer=verified,
        )

    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            topology=TopologyConfig(
                pattern="swarm",
                workers=[
                    WorkerSpec(
                        name="converter",
                        description="Converts temperatures and shows the formula used.",
                        instructions="After converting, hand off to the reviewer.",
                    ),
                    WorkerSpec(
                        name="reviewer",
                        description=("Checks conversions and writes the final answer."),
                        instructions=(
                            "Verify the arithmetic, then STOP with the answer."
                        ),
                    ),
                ],
            ),
            limits=ExecutionLimits(max_handoffs=1),
            observability=ObservabilityConfig(observers=[events.append]),
        )
    )
    answer = agent.invoke(
        "Convert 392 degrees Fahrenheit to Celsius and give the verified result."
    ).text
    assert [
        event.payload["worker"]
        for event in events
        if event.name == EventName.WORKER_COMPLETED
    ] == ["converter", "reviewer"]
    assert answer == verified
    print(answer)


if __name__ == "__main__":
    main()
