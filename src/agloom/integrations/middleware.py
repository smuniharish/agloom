"""ContextSage and BehaviorWeave integrations: ready-made middleware."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Self

from agxai import XAIRuntime
from behaviorweave import (
    ArgumentPrivacy,
    BehaviorEngine,
    BehaviorEvent,
    InterventionDecision,
    InterventionType,
)
from behaviorweave.integrations.langchain import BehaviorWeaveMiddleware
from contextsage import (
    AnalysisConfig,
    BudgetConfig,
    ContextSageConfig,
    EventSink,
    ModelBudget,
    ReductionConfig,
)
from contextsage.config import ContextSize, TriggerSpec
from contextsage.integrations.langchain import (
    IntelligentSummarizationMiddleware,
    LangChainMiddlewareConfig,
    LangChainSummaryModel,
    LangChainTokenCounter,
)
from langchain.agents.middleware import ToolCallRequest
from langchain_core.language_models import BaseChatModel
from parsefabric import Aggregate
from pydantic import Field, model_validator

from agloom.integrations._config import IntegrationConfig, config_compat
from agloom.loop.signals import behavior_signals


class ContextMiddlewareConfig(IntegrationConfig):
    """Model, token budgets, retention, analysis, and summary instrumentation."""

    model: BaseChatModel
    context_tokens: int = Field(default=128_000, gt=0)
    summary_tokens: int = Field(default=64_000, gt=0)
    trigger: TriggerSpec | None = ("messages", 40)
    keep: ContextSize | None = ("messages", 8)
    analysis: AnalysisConfig | None = None
    sink: EventSink | None = None
    explainability: XAIRuntime | None = None

    @model_validator(mode="after")
    def _validate_reduction(self) -> Self:
        ReductionConfig(trigger=self.trigger, keep=self.keep)
        return self


ContextMiddlewareConfig.model_rebuild(_types_namespace={"Aggregate": Aggregate})


@config_compat(ContextMiddlewareConfig, "model")
def context_middleware(
    config: ContextMiddlewareConfig,
) -> IntelligentSummarizationMiddleware:
    """Return contextsage middleware that summarizes long conversations.

    Before a model call whose history reaches `trigger`, older messages are
    summarized with `model`, keeping the latest `keep` messages verbatim;
    contextsage verifies that must-keep facts (IDs, numbers, addresses)
    survive the summary. Pass the result in `AgentConfig(middleware=...)`.

    Args:
        config: Summary model, thresholds, and optional analysis and event settings.
    """
    counter = LangChainTokenCounter()
    return IntelligentSummarizationMiddleware(
        LangChainMiddlewareConfig(
            context=ContextSageConfig(
                model=LangChainSummaryModel(config.model),
                budget=BudgetConfig(
                    target=ModelBudget(config.context_tokens),
                    summary=ModelBudget(config.summary_tokens),
                    target_counter=counter,
                    summary_counter=counter,
                ),
                reduction=ReductionConfig(trigger=config.trigger, keep=config.keep),
                analysis=config.analysis or AnalysisConfig(),
                sink=config.sink,
                runtime=config.explainability,
            )
        )
    )


class BehaviorMiddlewareConfig(IntegrationConfig):
    """Behavior engine, decision hook, and options for behaviorweave middleware."""

    engine: BehaviorEngine
    scope: str | Callable[[ToolCallRequest], str] | None = None
    on_decision: (
        Callable[[InterventionDecision, BehaviorEvent], Awaitable[None] | None] | None
    ) = None
    block_on: tuple[InterventionType, ...] = (
        InterventionType.STOP,
        InterventionType.PAUSE,
    )
    track_outcomes: bool = True
    formatter: Callable[[InterventionDecision], str] | None = None
    name: str | None = None
    argument_privacy: ArgumentPrivacy | None = None


@config_compat(BehaviorMiddlewareConfig, "engine")
def behavior_middleware(config: BehaviorMiddlewareConfig) -> BehaviorWeaveMiddleware:
    """Return behaviorweave middleware whose decisions steer Loop Engineering.

    The middleware evaluates every tool call with the engine's behavior
    policies and blocks calls the policies stop or pause. Each actionable
    decision is also recorded with
    [`behavior_signals`][agloom.behavior_signals], so the loop controller can
    stop, pause, replan, retry, or request human review within the
    `LoopPolicy`.

    Args:
        config: Behavior engine and middleware options. An optional decision
            hook is called after the loop signal is recorded.
    """
    on_decision = config.on_decision

    def decided(
        decision: InterventionDecision, event: BehaviorEvent
    ) -> Awaitable[None] | None:
        behavior_signals(decision, event)
        return on_decision(decision, event) if on_decision is not None else None

    return BehaviorWeaveMiddleware(
        config.engine,
        scope=config.scope,
        on_decision=decided,
        block_on=config.block_on,
        track_outcomes=config.track_outcomes,
        formatter=config.formatter,
        name=config.name,
        argument_privacy=config.argument_privacy,
    )
