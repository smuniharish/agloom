"""Planner: independent steps run in parallel waves, then one synthesis.

The Planner topology asks the model for a dependency-aware plan (validated as a
DAG), runs every step whose dependencies are met in parallel, and synthesizes
the step results. `ExecutionLimits` bounds the plan length and the fan-out.
Use it when a request splits into self-contained parts that can run at once.
This example uses a scripted model and a barrier to verify the two waves
without a model endpoint or timing assumptions.

Run:
    uv run python examples/03_planner.py
"""

from threading import Barrier

from _offline import DemoModel, ModelCall, call_tool

from agloom import AgentConfig, ExecutionLimits, TopologyConfig, create_agent


def main() -> None:
    parallel = Barrier(2, timeout=10)

    def reply(call: ModelCall):
        if "Plan" in call.tools:
            return call_tool(
                "Plan",
                steps=[
                    {"id": "hardware", "task": "Price the hardware at 500 dollars."},
                    {"id": "labor", "task": "Price the labor at 250 dollars."},
                    {
                        "id": "total",
                        "task": "Sum both subtotals.",
                        "depends_on": ["hardware", "labor"],
                    },
                ],
            )
        if "Combine the step results" in call.system:
            assert "Grand total: $750." in call.prompt
            return "Hardware $500 + labor $250 = $750."
        if "Price the hardware" in call.prompt:
            parallel.wait()
            return "Hardware subtotal: $500."
        if "Price the labor" in call.prompt:
            parallel.wait()
            return "Labor subtotal: $250."
        assert "Sum both subtotals." in call.prompt
        assert "[hardware] Hardware subtotal: $500." in call.prompt
        assert "[labor] Labor subtotal: $250." in call.prompt
        return "Grand total: $750."

    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            topology=TopologyConfig(pattern="planner"),
            limits=ExecutionLimits(max_plan_steps=3, max_workers=2),
        )
    )
    answer = agent.invoke("Report the project estimate.").text
    assert answer == "Hardware $500 + labor $250 = $750."
    print(answer)


if __name__ == "__main__":
    main()
