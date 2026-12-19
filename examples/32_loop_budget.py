"""Budgets: limits on tool calls, iterations, and active time.

`LoopPolicy` bounds every loop: `max_tool_calls` (shared by all iterations and
checked before each tool runs), `max_iterations`, `max_duration` (active
seconds, checked when each iteration ends; waiting for a human does not
count), `max_retries`, and `max_replans`. Exhausting a budget ends an
unfinished loop with a precise termination reason instead of a runaway agent;
a result that already satisfies the objective still completes. This example
uses a scripted model to verify count limits without depending on wall time.

Run:
    uv run python examples/32_loop_budget.py
"""

from _offline import DemoModel, ModelCall, call_tool

from agloom import (
    AgentConfig,
    DefaultLoopEvaluator,
    LoopBudgetExceededError,
    LoopConfig,
    LoopInvocationRequest,
    LoopPolicy,
    LoopTerminationReason,
    TopologyConfig,
    create_agent,
)


def main() -> None:
    lookups: list[str] = []

    def stock_level(sku: str) -> str:
        """Return the units in stock for one product."""
        lookups.append(sku)
        return f"{sku}: 12 units in stock."

    def lookup(call: ModelCall):
        assert "stock_level" in call.tools
        return call_tool("stock_level", sku=f"SKU-{len(lookups) + 1}")

    tool_budget = create_agent(
        AgentConfig(
            model=DemoModel(reply=lookup),
            tools=[stock_level],
            topology=TopologyConfig(pattern="react"),
            loop=LoopConfig(
                policy=LoopPolicy(max_tool_calls=2), evaluator=DefaultLoopEvaluator()
            ),
        )
    ).invoke_loop(
        LoopInvocationRequest(
            input="Check the stock of SKU-1, SKU-2, SKU-3, and SKU-4, "
            "one tool call per SKU."
        )
    )
    assert tool_budget.state.termination_reason is LoopTerminationReason.TOOL_CALL_LIMIT
    assert isinstance(tool_budget.error, LoopBudgetExceededError)
    assert lookups == ["SKU-1", "SKU-2"]
    print(f"Tool-call budget: stopped after {len(lookups)} calls ({tool_budget.error})")

    iteration_budget = create_agent(
        AgentConfig(
            model=DemoModel(reply=lambda _: "A suggestion, not a finished objective."),
            topology=TopologyConfig(pattern="react"),
            loop=LoopConfig(
                policy=LoopPolicy(max_iterations=2), evaluator=DefaultLoopEvaluator()
            ),
        )
    ).invoke_loop(
        LoopInvocationRequest(input="Suggest a name for an internal code-review bot.")
    )
    state = iteration_budget.state
    assert state.termination_reason is LoopTerminationReason.ITERATION_LIMIT
    assert state.iteration == 2
    print(f"Iteration budget: stopped after {state.iteration} iterations")


if __name__ == "__main__":
    main()
