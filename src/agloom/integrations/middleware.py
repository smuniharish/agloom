"""contextsage and behaviorweave integrations: ready-made middleware."""

from __future__ import annotations

from typing import Any

from agxai import XAIRuntime
from behaviorweave import BehaviorEngine
from behaviorweave.integrations.langchain import BehaviorWeaveMiddleware
from contextsage import (
    AnalysisConfig,
    BudgetConfig,
    ContextSageConfig,
    EventSink,
    ModelBudget,
    ReductionConfig,
)
from contextsage.integrations.langchain import (
    IntelligentSummarizationMiddleware,
    LangChainMiddlewareConfig,
    LangChainSummaryModel,
    LangChainTokenCounter,
)
from langchain_core.language_models import BaseChatModel

from agloom.loop.signals import behavior_signals


def context_middleware(
    model: BaseChatModel,
    *,
    context_tokens: int = 128_000,
    summary_tokens: int = 64_000,
    trigger: Any = ("messages", 40),
    keep: Any = ("messages", 8),
    analysis: AnalysisConfig | None = None,
    sink: EventSink | None = None,
    explainability: XAIRuntime | None = None,
) -> IntelligentSummarizationMiddleware:
    """Return contextsage middleware that summarizes long conversations.

    Before a model call whose history reaches `trigger`, older messages are
    summarized with `model`, keeping the latest `keep` messages verbatim;
    contextsage verifies that must-keep facts (IDs, numbers, addresses)
    survive the summary. Pass the result in `create_agent(middleware=...)`.

    Args:
        model: The chat model that writes summaries.
        context_tokens: Context window of the agent's model, in tokens.
        summary_tokens: Context window of the summary model, in tokens.
        trigger: When to summarize, as a contextsage trigger such as
            `("messages", 40)` or `("tokens", 100_000)`.
        keep: How much recent history to keep verbatim, such as
            `("messages", 8)`.
        analysis: Content analysis options; contextsage defaults if omitted.
        sink: Receives a content-free event for each summary.
        explainability: The agxai runtime that records summarization.
    """
    counter = LangChainTokenCounter()
    return IntelligentSummarizationMiddleware(
        LangChainMiddlewareConfig(
            context=ContextSageConfig(
                model=LangChainSummaryModel(model),
                budget=BudgetConfig(
                    target=ModelBudget(context_tokens),
                    summary=ModelBudget(summary_tokens),
                    target_counter=counter,
                    summary_counter=counter,
                ),
                reduction=ReductionConfig(trigger=trigger, keep=keep),
                analysis=analysis or AnalysisConfig(),
                sink=sink,
                runtime=explainability,
            )
        )
    )


def behavior_middleware(
    engine: BehaviorEngine,
    *,
    scope: str | None = None,
    on_decision: Any = None,
    **options: Any,
) -> BehaviorWeaveMiddleware:
    """Return behaviorweave middleware whose decisions steer Loop Engineering.

    The middleware evaluates every tool call with the engine's behavior
    policies and blocks calls the policies stop or pause. Each actionable
    decision is also recorded with
    [`behavior_signals`][agloom.behavior_signals], so the loop controller can
    stop, pause, replan, retry, or request human review within the
    `LoopPolicy`.

    Args:
        engine: The behavior engine with the application's policies.
        scope: The behavior scope, such as a session or incident id.
        on_decision: An additional decision hook, called after the loop
            signal is recorded.
        **options: Other `BehaviorWeaveMiddleware` options, such as
            `block_on` or `formatter`.
    """

    def decided(decision: Any, event: Any) -> Any:
        behavior_signals(decision, event)
        return on_decision(decision, event) if on_decision is not None else None

    return BehaviorWeaveMiddleware(engine, scope=scope, on_decision=decided, **options)
