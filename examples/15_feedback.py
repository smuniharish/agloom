"""Human feedback: corrections on a thread reach the agent's next run.

Pass a `feedback_manager.FeedbackManager` as `feedback=`. Before each loop
iteration, Agloom collects the human feedback submitted for the conversation
thread and applies it as context. The application owns resolution. This
example uses a scripted model and an in-memory feedback store: it verifies
the feedback lifecycle, not restart recovery. Agents with feedback use the
async APIs.

Run:
    uv run python examples/15_feedback.py
"""

import asyncio

from _offline import DemoModel, ModelCall, call_tool
from feedback_manager import (
    CloseFeedbackRequest,
    FeedbackCategory,
    FeedbackIdRequest,
    FeedbackManager,
    FeedbackSource,
    FeedbackStatus,
    FeedbackTarget,
    FeedbackTargetType,
    SubmitFeedbackRequest,
)
from langchain_core.messages import AIMessage

from agloom import AgentConfig, TopologyConfig, create_agent


def support_hours() -> str:
    """Return the customer-support closing time from the published schedule."""
    return "Customer support closes at 5 PM."


def reply(call: ModelCall) -> str | AIMessage:
    if "product launch" in call.prompt:
        return "Today support closes at 7 PM."
    if call.messages[-1].type == "tool":
        return call.messages[-1].text
    return call_tool("support_hours")


async def main() -> None:
    async with FeedbackManager(learning=False) as manager:
        agent = create_agent(
            AgentConfig(
                model=DemoModel(reply=reply),
                tools=[support_hours],
                topology=TopologyConfig(pattern="react"),
                feedback=manager,
            )
        )
        config = {"configurable": {"thread_id": "support-desk-42"}}
        question = "When does customer support close today? Answer in one sentence."

        before = await agent.ainvoke(question, config)
        assert before.text == "Customer support closes at 5 PM."
        print("Before feedback:", before.text)

        correction = await manager.submit(
            SubmitFeedbackRequest(
                source=FeedbackSource.HUMAN,
                category=FeedbackCategory.CORRECTION,
                target=FeedbackTarget(
                    type=FeedbackTargetType.THREAD, id="support-desk-42"
                ),
                payload={
                    "text": "Today support closes at 7 PM because of the product "
                    "launch; the published schedule is outdated."
                },
                idempotency_key="support-hours-launch-day",
            )
        )

        after = await agent.ainvoke(question, config)
        assert after.text == "Today support closes at 7 PM."
        print("After feedback: ", after.text)

        feedback_id = FeedbackIdRequest(feedback_id=correction.feedback_id)
        applied = await manager.get(feedback_id)
        assert applied is not None
        assert applied.status == FeedbackStatus.HANDLED, applied.status
        resolved = await manager.resolve(
            CloseFeedbackRequest(
                feedback_id=correction.feedback_id,
                resolution={"schedule_updated": True},
            )
        )
        assert resolved.status == FeedbackStatus.RESOLVED
        print(f"Feedback lifecycle: handled by the agent -> {resolved.status}")


if __name__ == "__main__":
    asyncio.run(main())
