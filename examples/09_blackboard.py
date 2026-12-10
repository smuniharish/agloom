"""Blackboard: specialists contribute to a shared workspace in parallel.

Every contributor reads the request and writes its findings to a shared
blackboard; a synthesis step combines them into one answer. Contributors run
concurrently (bounded by `ExecutionLimits.max_workers`). Use it for
multi-perspective analysis, such as cost, latency, and risk reviews. Peers
write independent entries; the synthesizer reads the combined workspace.
A barrier verifies overlap between the two scripted contributors.

Run:
    uv run python examples/09_blackboard.py
"""

from threading import Barrier

from _offline import DemoModel, ModelCall

from agloom import (
    AgentConfig,
    ExecutionLimits,
    TopologyConfig,
    WorkerSpec,
    create_agent,
)


def main() -> None:
    parallel = Barrier(2, timeout=10)
    latency = "A is faster: 120 ms versus 200 ms."
    cost = "B is cheaper: $0.01 versus $0.02 per request."

    def reply(call: ModelCall) -> str:
        if "Combine the board contributions" in call.system:
            assert f"[latency_analyst] {latency}" in call.prompt
            assert f"[cost_analyst] {cost}" in call.prompt
            return f"{latency} {cost}"
        parallel.wait()
        if "You are latency_analyst" in call.system:
            return latency
        assert "You are cost_analyst" in call.system
        return cost

    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            limits=ExecutionLimits(max_workers=2),
            topology=TopologyConfig(
                pattern="blackboard",
                workers=[
                    WorkerSpec(
                        name="latency_analyst",
                        description="Assesses only the latency figures provided.",
                    ),
                    WorkerSpec(
                        name="cost_analyst",
                        description="Assesses only the per-request costs provided.",
                    ),
                ],
            ),
        )
    )

    answer = agent.invoke(
        "Compare two API options using only these facts: option A has 120 ms "
        "latency and costs $0.02 per request; option B has 200 ms latency and "
        "costs $0.01 per request. Summarize the trade-off and quote every figure."
    ).text
    assert answer == f"{latency} {cost}"
    print(answer)


if __name__ == "__main__":
    main()
