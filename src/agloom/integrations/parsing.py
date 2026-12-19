"""parsefabric integration: turn raw tool output into structured evidence."""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol, runtime_checkable

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command
from parsefabric import (
    Aggregate,
    ParseContext,
    ParseEngine,
    Parser,
    ParseRequest,
    ParseResult,
)
from pydantic import Field

from agloom._asynchrony import async_only
from agloom.integrations._config import IntegrationConfig, config_compat
from agloom.integrations._shared import sync_unsupported


@runtime_checkable
class _ParseEngine(Protocol):
    async def parse(self, request: ParseRequest) -> ParseResult: ...


class ToolOutputParsingConfig(IntegrationConfig):
    """Tool-name-to-parser mapping and an optional application-owned parse engine."""

    parsers: Mapping[str, Parser[Aggregate]] = Field(min_length=1)
    engine: _ParseEngine | None = None


class ToolOutputParsingMiddleware(AgentMiddleware):
    """Parse the output of selected tools with parsefabric parsers.

    After a configured tool succeeds, its text output is parsed with the
    tool's parser (for example `ApplicationLogParser` for a log tool). The
    `ParseResult` becomes the `ToolMessage` artifact, for the application and
    later middleware, and a one-line digest of the event types is appended to
    the content the model reads. Parsing is best effort: when it fails, the
    output is returned unchanged with a note.

    Parsing is asynchronous: run the agent with `ainvoke`, `astream`, or
    `ainvoke_loop`.

    Args:
        config: At least one parser, and optionally a custom parse engine.
    """

    @config_compat(ToolOutputParsingConfig, "parsers", method=True)
    def __init__(self, config: ToolOutputParsingConfig) -> None:
        super().__init__()
        self._parsers = dict(config.parsers)
        self._engine = config.engine or ParseEngine()

    @property
    def name(self) -> str:
        """The middleware name."""
        return "agloom_tool_output_parsing"

    @async_only
    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        """Reject synchronous execution of parsed tools; parsing is asynchronous."""
        if request.tool_call["name"] not in self._parsers:
            return handler(request)
        raise sync_unsupported("ToolOutputParsingMiddleware")

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        """Run the tool, then parse its output."""
        result = await handler(request)
        parser = self._parsers.get(request.tool_call["name"])
        if parser is None or not isinstance(result, ToolMessage):
            return result
        if result.status == "error":
            return result
        text = result.text
        try:
            parsed = await self._engine.parse(
                ParseRequest(
                    parser=parser,
                    source=text,
                    context=ParseContext(source_id=result.tool_call_id or result.name),
                )
            )
        # Best effort: a failing or timed-out parser leaves the output unchanged.
        except Exception as error:
            note = f"\n\n[Output could not be parsed: {type(error).__name__}]"
            return result.model_copy(update={"content": text + note})
        counts = Counter(event.event_type for event in parsed.events)
        digest = ", ".join(f"{kind} x{count}" for kind, count in counts.most_common())
        summary = f"\n\n[Parsed {len(parsed.events)} events: {digest or 'none'}]"
        return result.model_copy(update={"content": text + summary, "artifact": parsed})
