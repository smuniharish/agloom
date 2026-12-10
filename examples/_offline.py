"""A small scripted LangChain model for examples that need no credentials."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool


@dataclass(frozen=True)
class ModelCall:
    messages: list[BaseMessage]
    tools: tuple[str, ...]

    @property
    def system(self) -> str:
        return "\n".join(
            message.text for message in self.messages if message.type == "system"
        )

    @property
    def prompt(self) -> str:
        return "\n".join(message.text for message in self.messages)


class DemoModel(BaseChatModel):
    reply: Callable[[ModelCall], AIMessage | str]

    @property
    def _llm_type(self) -> str:
        return "agloom-example"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        names = tuple(tool["function"]["name"] for tool in kwargs.get("tools") or ())
        output = self.reply(ModelCall(messages, names))
        answer = AIMessage(content=output) if isinstance(output, str) else output
        return ChatResult(generations=[ChatGeneration(message=answer)])

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: Any = None,
        **kwargs: Any,
    ) -> Runnable[Any, AIMessage]:
        return self.bind(
            tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs
        )


def call_tool(name: str, **arguments: Any) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": arguments, "id": uuid4().hex}],
    )
