"""A scripted LangChain chat model for offline tests of Agloom extensions."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ConfigDict, Field


class ScriptedChatModel(BaseChatModel):
    """Answers each call with `respond(messages)`, or the next queued answer."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    # Answers are AIMessage or str; `Any` keeps pydantic from coercing strings.
    respond: Callable[[list[BaseMessage]], Any] | None = None
    queue: list[Any] = Field(default_factory=list)
    prompts: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.prompts.append("\n".join(message.text for message in messages))
        answer = self.respond(messages) if self.respond else self.queue.pop(0)
        if not isinstance(answer, AIMessage):
            answer = AIMessage(content=answer)
        return ChatResult(generations=[ChatGeneration(message=answer)])

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: Any = None, **kwargs: Any
    ) -> Runnable[Any, AIMessage]:
        formatted = [convert_to_openai_tool(tool) for tool in tools]
        return self.bind(tools=formatted, **kwargs)
