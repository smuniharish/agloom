"""Context management: ContextSage summarizes long histories without losing facts.

`contextsage.integrations.langchain.IntelligentSummarizationMiddleware` replaces
LangChain's summarization middleware with an information-aware one: it compacts
structured content, writes a summary, and verifies that must-keep facts (IDs,
numbers, addresses) survived. Pass it in `middleware=`; Agloom applies
middleware to every agent it builds. The configured `EventSink` receives a
content-free event per rewrite.

Run:
    uv run python examples/14_context.py
"""

from _support import real_model, verified_text
from contextsage import (
    BudgetConfig,
    ContextSageConfig,
    EventSink,
    ModelBudget,
    ReductionConfig,
    SummarizationEvent,
)
from contextsage.integrations.langchain import (
    IntelligentSummarizationMiddleware,
    LangChainMiddlewareConfig,
    LangChainSummaryModel,
    LangChainTokenCounter,
)

from agloom import AgentConfig, TopologyConfig, create_agent

CONVERSATION = [
    ("user", "Hi, I'm Dana. Order ORD-48213 arrived with a cracked screen."),
    ("assistant", "Sorry, Dana. I opened case CASE-7781 for order ORD-48213."),
    ("user", "The courier was TransFast, tracking number TF-55120."),
    ("assistant", "Thanks, I added tracking number TF-55120 to the case."),
    ("user", "I would prefer a replacement over a refund."),
    ("assistant", "Understood, we will send a replacement."),
    ("user", "Please ship it to my office at 12 Harbor Street, Leeds."),
    ("assistant", "Noted: the replacement ships to 12 Harbor Street, Leeds."),
    (
        "user",
        "Summarize my case in one sentence: the order number, the case number, "
        "and where the replacement ships.",
    ),
]


class Recorder(EventSink):
    """Keeps every summarization event for inspection."""

    def __init__(self) -> None:
        self.events: list[SummarizationEvent] = []

    async def emit(self, event: SummarizationEvent) -> None:
        self.events.append(event)


def main() -> None:
    model = real_model()
    recorder = Recorder()
    counter = LangChainTokenCounter()
    summarizer = IntelligentSummarizationMiddleware(
        LangChainMiddlewareConfig(
            context=ContextSageConfig(
                model=LangChainSummaryModel(model),
                budget=BudgetConfig(
                    target=ModelBudget(128_000),
                    summary=ModelBudget(64_000),
                    target_counter=counter,
                    summary_counter=counter,
                ),
                reduction=ReductionConfig(
                    trigger=("messages", 6), keep=("messages", 2)
                ),
                sink=recorder,
            )
        )
    )
    agent = create_agent(
        AgentConfig(
            model=model,
            middleware=[summarizer],
            topology=TopologyConfig(pattern="react"),
        )
    )

    answer = agent.invoke(CONVERSATION)

    assert recorder.events, "the history should have been summarized"
    event = recorder.events[-1]
    print(verified_text(answer, "ORD-48213", "CASE-7781", "Harbor"))
    print(
        f"Summarized {event.input_messages} -> {event.output_messages} messages; "
        f"must-preserve facts: {event.must_preserve_facts}; "
        f"validation: {event.validation_status}"
    )


if __name__ == "__main__":
    main()
