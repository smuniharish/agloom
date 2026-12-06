"""Helpers both feature areas share: API errors, the model, and MCP results."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from contextsage import (
    AnalysisConfig,
    BudgetConfig,
    ContextSageConfig,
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
from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI

from .settings import Settings, model_api_key


class ApiError(Exception):
    """A request that cannot be completed, with its HTTP status."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def chat_model(settings: Settings, *, timeout: float) -> ChatOpenAI | None:
    """Return the OpenAI-compatible model, or `None` without an API key."""
    api_key = model_api_key()
    if api_key is None:
        return None
    return ChatOpenAI(
        model=settings.model,
        base_url=settings.model_base_url,
        api_key=api_key,
        timeout=timeout,
        max_retries=2,
        use_responses_api=False,
    )


def summarization(
    model: BaseChatModel,
    *,
    trigger_tokens: int,
    keep_messages: int,
    analysis: AnalysisConfig | None = None,
) -> IntelligentSummarizationMiddleware:
    """Return the ContextSage middleware that summarizes long tool conversations.

    Histories above `trigger_tokens` are summarized, keeping the latest
    `keep_messages` messages. `analysis` overrides ContextSage's content
    analysis, for example to disable its code detector offline.
    """
    counter = LangChainTokenCounter()
    return IntelligentSummarizationMiddleware(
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
                    trigger=("tokens", trigger_tokens),
                    keep=("messages", keep_messages),
                ),
                analysis=analysis if analysis is not None else AnalysisConfig(),
            )
        )
    )


def text(value: Any) -> str:
    """Return the text of an MCP tool, resource, or prompt result."""
    if isinstance(value, BaseMessage):
        return value.text
    if isinstance(value, str):
        return value
    messages = getattr(value, "messages", None)
    if messages is not None:
        return "\n".join(text(message.content) for message in messages)
    content = getattr(value, "text", None)
    if isinstance(content, str):
        return content
    if isinstance(value, list | tuple):
        return "\n".join(text(item) for item in value)
    return str(value)


def recorded_at(receipt: Any) -> datetime | None:
    """Return the timestamp of a register receipt, if it carries a valid one."""
    # Receipts of reconciled actions are supplied by an operator.
    value = receipt.get("recorded_at") if isinstance(receipt, Mapping) else None
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
