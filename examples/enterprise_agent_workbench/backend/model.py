"""OpenAI-compatible chat model configured by the EXPLABS_* environment."""

from __future__ import annotations

import os

from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI


def model_configured() -> bool:
    return bool(os.getenv("EXPLABS_API_KEY"))


def chat_model(purpose: str, *, timeout: float, max_retries: int) -> BaseChatModel:
    """Build the chat model, naming `purpose` when the key is missing."""
    key = os.getenv("EXPLABS_API_KEY")
    if not key:
        raise RuntimeError(f"EXPLABS_API_KEY is required {purpose}")
    return ChatOpenAI(
        model=os.getenv("EXPLABS_MODEL", "gpt-5.6-luna"),
        base_url=os.getenv("EXPLABS_BASE_URL", "https://api.experientiallabs.ai/v1"),
        api_key=key,
        timeout=timeout,
        max_retries=max_retries,
        use_responses_api=False,
    )
