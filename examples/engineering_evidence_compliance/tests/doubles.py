"""Deterministic doubles both areas' offline tests share."""

from __future__ import annotations

import hashlib
import itertools
import json
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from pydantic import ConfigDict, PrivateAttr

from agloom import AgentEvent

_IDS = itertools.count(1)


def metric_value(
    reader: InMemoryMetricReader, name: str, attributes: Mapping[str, str]
) -> float:
    """Return the value (or histogram count) of the point with `attributes`."""
    data = reader.get_metrics_data()
    for resource in data.resource_metrics if data is not None else ():
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if metric.name != name:
                    continue
                for point in metric.data.data_points:
                    if dict(point.attributes or {}) == dict(attributes):
                        return getattr(point, "value", None) or getattr(
                            point, "count", 0
                        )
    return 0


class Call:
    """One model call: the messages and the tools offered with it."""

    def __init__(self, messages: Sequence[BaseMessage], tools: Sequence[str]) -> None:
        self.messages = list(messages)
        self.tools = tuple(tools)

    @property
    def last(self) -> BaseMessage:
        return self.messages[-1]

    @property
    def prompt(self) -> str:
        return "\n".join(message.text for message in self.messages)


class ScriptedChatModel(BaseChatModel):
    """A chat model whose replies come from a responder function."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    responder: Callable[[Call], AIMessage | str]
    _calls: list[Call] = PrivateAttr(default_factory=list)
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    @property
    def calls(self) -> list[Call]:
        with self._lock:
            return list(self._calls)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        names = [
            tool["function"]["name"]
            for tool in kwargs.get("tools") or []
            if isinstance(tool, Mapping) and "function" in tool
        ]
        call = Call(messages, names)
        with self._lock:
            self._calls.append(call)
        response = self.responder(call)
        message = (
            response if isinstance(response, AIMessage) else AIMessage(content=response)
        )
        return ChatResult(generations=[ChatGeneration(message=message)])

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: Any = None,
        **kwargs: Any,
    ) -> Runnable[Any, AIMessage]:
        del tool_choice
        return self.bind(
            tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs
        )


def tool_call(name: str, args: Mapping[str, Any] | None = None) -> AIMessage:
    """An AI message that calls one tool."""
    return AIMessage(
        content="",
        tool_calls=[
            {"name": name, "args": dict(args or {}), "id": f"call_{next(_IDS)}"}
        ],
    )


def structured(preamble: str, payload: Mapping[str, Any]) -> AIMessage:
    """An AI message carrying an xstructured report envelope after `preamble`."""
    envelope = f"<xstructured>{json.dumps(payload)}</xstructured>"
    return AIMessage(content=f"{preamble}\n{envelope}")


class HashEmbeddings(Embeddings):
    """Deterministic 384-dimensional word-hash embeddings for pgvector tables."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        vector = [0.0] * 383 + [0.01]
        for word in text.casefold().split():
            digest = hashlib.sha256(word.strip(".,:#/").encode("utf-8")).digest()
            vector[int.from_bytes(digest[:2], "big") % 383] += 1.0
        return vector


class EventLog(list[AgentEvent]):
    """An observer that records Agloom events."""

    def __call__(self, event: AgentEvent) -> None:
        self.append(event)

    @property
    def names(self) -> list[str]:
        return [str(event.name) for event in self]
