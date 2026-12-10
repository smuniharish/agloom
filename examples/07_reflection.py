"""Reflection: draft, review against the request, revise until approved.

A drafter writes an answer, a reviewer returns a structured verdict (approved,
or concrete issues), and a reviser fixes the issues. The run stops as soon as
a review approves the answer, or after `max_reflections` rounds. Use it when
correctness matters more than latency.
The scripted model produces an incorrect draft so the fix can be verified.

Run:
    uv run python examples/07_reflection.py
"""

from _offline import DemoModel, ModelCall, call_tool

from agloom import AgentConfig, TopologyConfig, create_agent


def main() -> None:
    draft = "Earth orbits the Sun every 365 days."
    corrected = "Earth orbits the Sun in about 365.25 days, so leap years add a day."
    issue = "Account for the extra quarter-day and explain the leap day."
    verdicts = []

    def reply(call: ModelCall):
        if "Review" in call.tools:
            text = call.messages[-1].text
            assert draft in text or corrected in text
            approved = corrected in text
            verdicts.append(approved)
            return call_tool(
                "Review", approved=approved, issues=[] if approved else [issue]
            )
        if "Revise the answer" in call.system:
            assert draft in call.prompt
            assert issue in call.prompt
            return corrected
        assert "Write a complete, correct answer" in call.system
        return draft

    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            topology=TopologyConfig(pattern="reflection", max_reflections=2),
        )
    )
    answer = agent.invoke("Explain why we have leap days.").text
    assert verdicts == [False, True]
    assert answer == corrected
    print(answer)


if __name__ == "__main__":
    main()
