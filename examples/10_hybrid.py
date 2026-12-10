"""Hybrid: compose two to four topologies in sequence.

`pattern="hybrid"` with `composition=[...]` runs the child topologies in order
and passes each result forward. Here ReAct gathers a figure with a tool and
Reflection reviews and polishes the answer: tool use and quality control in
one run.
The scripted model checks the ReAct result reaches Reflection and then
reviews its draft.

Run:
    uv run python examples/10_hybrid.py
"""

from _offline import DemoModel, ModelCall, call_tool
from langchain_core.messages import ToolMessage

from agloom import AgentConfig, TopologyConfig, create_agent


def main() -> None:
    sums: list[tuple[int, int]] = []
    reviews: list[str] = []
    final = "Search and email generated 2,080 visits."

    def add(left: int, right: int) -> int:
        """Add two integers exactly."""
        sums.append((left, right))
        return left + right

    def reply(call: ModelCall):
        if "Review" in call.tools:
            assert final in call.prompt
            reviews.append(final)
            return call_tool("Review", approved=True)
        if "Write a complete, correct answer" in call.system:
            assert "Total from the calculator: 2080." in call.prompt
            return final
        if isinstance(call.messages[-1], ToolMessage):
            return f"Total from the calculator: {call.messages[-1].text}."
        assert "add" in call.tools
        return call_tool("add", left=1250, right=830)

    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            tools=[add],
            topology=TopologyConfig(
                pattern="hybrid", composition=["react", "reflection"]
            ),
        )
    )

    answer = agent.invoke(
        "Use the add tool to total 1250 visits from search and 830 visits from "
        "email, then write one sentence reporting the total visits."
    ).text
    assert sums == [(1250, 830)]
    assert reviews == [final]
    assert answer == final
    print(answer)


if __name__ == "__main__":
    main()
