"""agskillmanager integration: inject relevant skills into every model call."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain_core.messages import SystemMessage
from skill_manager.api import SkillManager
from skill_manager.requests import (
    BuildBundleRequest,
    DiscoverSkillsRequest,
    SkillDiscoveryFilters,
)

from agloom._asynchrony import async_only
from agloom.errors import ConfigurationError
from agloom.integrations._shared import (
    BoundedCache,
    latest_human_text,
    sync_unsupported,
)

_HEADER = "## Skills\nFollow these skill instructions when they apply:"


class SkillsMiddleware(AgentMiddleware):
    """Add the instructions of the skills relevant to a request to its system prompt.

    For each model call, the latest user message is used to discover skills in
    an application-owned agskillmanager `SkillManager`. The discovered skills
    are resolved into a bundle, with dependencies in order, and the bundle
    instructions are appended to the system prompt. Bundles are cached per
    request text, so a multi-step run discovers its skills once.

    The `SkillManager` API is asynchronous: run the agent with `ainvoke`,
    `astream`, or `ainvoke_loop`. The application owns the manager's lifecycle.

    Registered skill instructions become system instructions, so register only
    skills whose content the application controls. The user's message selects
    skills but is never copied into the system message.

    Args:
        manager: The skill manager to discover skills in.
        top_k: Maximum number of skills discovered per request.
        filters: Optional discovery filters, such as a required tag.
        cache_size: Number of request texts whose bundles are cached.

    Raises:
        ConfigurationError: If `top_k` or `cache_size` is not positive.
    """

    def __init__(
        self,
        manager: SkillManager,
        *,
        top_k: int = 3,
        filters: SkillDiscoveryFilters | None = None,
        cache_size: int = 128,
    ) -> None:
        super().__init__()
        if top_k < 1:
            raise ConfigurationError("top_k must be at least 1")
        self._manager = manager
        self._top_k = top_k
        self._filters = filters or SkillDiscoveryFilters()
        self._cache: BoundedCache[tuple[str, ...]] = BoundedCache(cache_size)

    @property
    def name(self) -> str:
        """The middleware name."""
        return "agloom_skills"

    @async_only
    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Any],
    ) -> Any:
        """Reject synchronous execution; skill discovery is asynchronous."""
        raise sync_unsupported("SkillsMiddleware")

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[Any]],
    ) -> Any:
        """Append the instructions of the relevant skills to the system prompt."""
        query = latest_human_text(request.messages)
        instructions = await self.instructions(query) if query else ()
        if not instructions:
            return await handler(request)
        sections = [request.system_prompt, _HEADER, *instructions]
        prompt = "\n\n".join(section for section in sections if section)
        return await handler(request.override(system_message=SystemMessage(prompt)))

    async def instructions(self, query: str) -> tuple[str, ...]:
        """Return the bundled instructions of the skills relevant to `query`."""
        cached = self._cache.get(query)
        if cached is not None:
            return cached
        skills = await self._manager.discover(
            DiscoverSkillsRequest(query=query, top_k=self._top_k, filters=self._filters)
        )
        instructions: tuple[str, ...] = ()
        if skills:
            bundle = await self._manager.build_bundle(
                BuildBundleRequest(skills=tuple(skills))
            )
            instructions = tuple(text for text in bundle.instructions if text.strip())
        self._cache.put(query, instructions)
        return instructions
