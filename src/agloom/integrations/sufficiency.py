"""sufficiency-engine integration: ask for missing information before working."""

from __future__ import annotations

from typing import Any

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage
from pydantic import Field
from sufficiency_engine import AssessmentRequest, AssessmentResult, SufficiencyEngine

from agloom._asynchrony import async_only
from agloom.integrations._config import IntegrationConfig, config_compat
from agloom.integrations._shared import (
    BoundedCache,
    latest_human_text,
    sync_unsupported,
)


class SufficiencyMiddlewareConfig(IntegrationConfig):
    """Assessment engine and the number of request texts to cache."""

    engine: SufficiencyEngine
    cache_size: int = Field(default=128, ge=1)


class SufficiencyMiddleware(AgentMiddleware):
    """Check that a request has the information it needs before the agent works.

    Before an agent starts, the latest user message is assessed with an
    application-owned sufficiency-engine `SufficiencyEngine`. A sufficient
    request runs normally. Otherwise the agent ends at once and answers with
    the engine's clarifying questions (or, without questions, the blocking
    requirements), so the model never guesses missing facts. The user's
    reply, with the missing information, is a new request that is assessed
    again. Assessments are cached per request text.

    The engine is asynchronous: run the agent with `ainvoke`, `astream`, or
    `ainvoke_loop`.

    Args:
        config: Assessment engine and cache configuration.
    """

    @config_compat(SufficiencyMiddlewareConfig, "engine", method=True)
    def __init__(self, config: SufficiencyMiddlewareConfig) -> None:
        super().__init__()
        self._engine = config.engine
        self._cache: BoundedCache[AssessmentResult] = BoundedCache(config.cache_size)

    @property
    def name(self) -> str:
        """The middleware name."""
        return "agloom_sufficiency"

    @async_only
    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        """Reject synchronous execution; assessment is asynchronous."""
        raise sync_unsupported("SufficiencyMiddleware")

    @hook_config(can_jump_to=["end"])
    async def abefore_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        """End with clarifying questions when the request is not sufficient."""
        task = latest_human_text(state.get("messages", ()))
        if not task:
            return None
        result = await self.assess(task)
        if result.sufficient:
            return None
        return {
            "messages": [AIMessage(content=_clarification(result))],
            "jump_to": "end",
        }

    async def assess(self, task: str) -> AssessmentResult:
        """Return the (cached) sufficiency assessment of `task`."""
        cached = self._cache.get(task)
        if cached is not None:
            return cached
        result = await self._engine.execute(AssessmentRequest(task=task))
        self._cache.put(task, result)
        return result


def _clarification(result: AssessmentResult) -> str:
    questions = [question.text for question in result.questions]
    if not questions:
        questions = [
            requirement.description
            for requirement in result.requirements
            if requirement.blocking
        ]
    lines = ["I need more information before I can do this:"]
    lines.extend(f"- {item}" for item in questions)
    if len(lines) == 1:
        lines.append(f"- {result.completion_reason}")
    return "\n".join(lines)
