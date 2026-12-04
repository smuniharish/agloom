"""Translate an Agloom run's stream into official AG-UI protocol events.

`ag-ui-langgraph` wraps a compiled LangGraph graph; an Agloom `Agent` is a
LangChain `Runnable` that selects and composes graphs at run time, so this
module maps Agloom's public stream modes onto `ag_ui.core` events instead.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

from ag_ui.core import (
    BaseEvent,
    CustomEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolMessage

AGLOOM_EVENT = "agloom.event"
WORKER_END = {"WorkerCompleted", "WorkerFailed", "WorkerTimedOut"}


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def content_text(message: Any) -> str:
    if isinstance(message, BaseMessage):
        return message.text
    if isinstance(message, str):
        return message
    return json.dumps(message, default=str)


class RunTranslator:
    """Stateful mapping for one AG-UI run; keeps start/end events balanced."""

    def __init__(self, tools: set[str]) -> None:
        self._tools = tools
        self._current: str | None = None
        self._text: str | None = None
        self._calls: dict[tuple[str, int], str] = {}
        self._open_calls: list[str] = []
        self._steps: list[str] = []
        self.texts: dict[str, str] = {}
        self.topology: str | None = None
        self.selection_reason = ""
        self.termination: str | None = None
        self.workers: list[str] = []
        self.tool_results = 0
        self.interrupts: tuple[Any, ...] = ()
        self.final: dict[str, Any] | None = None

    def feed(self, mode: str, data: Any) -> Iterator[BaseEvent]:
        if mode == "custom":
            yield from self._custom(data)
        elif mode == "messages":
            yield from self._message(data[0])
        elif mode == "updates" and isinstance(data, dict):
            self.interrupts = tuple(data.get("__interrupt__", ())) or self.interrupts
        elif mode == "values" and isinstance(data, dict) and "state" in data:
            self.final = data

    def close(self) -> Iterator[BaseEvent]:
        yield from self._close_message()
        while self._steps:
            yield StepFinishedEvent(step_name=self._steps.pop())

    def _custom(self, data: Any) -> Iterator[BaseEvent]:
        if not isinstance(data, dict) or "agloom_event" not in data:
            return
        name = str(data["agloom_event"])
        if name == "LoopTerminated":
            self.termination = str(data.get("termination_reason") or "") or None
        if name == "TopologySelected" and not int(data.get("depth") or 0):
            self.topology = str(data.get("topology") or "direct")
            self.selection_reason = str(data.get("reason") or "")
        worker = data.get("worker")
        if name == "WorkerStarted" and worker:
            if worker not in self.workers:
                self.workers.append(str(worker))
            self._steps.append(str(worker))
            yield StepStartedEvent(step_name=str(worker))
        elif name in WORKER_END and worker and str(worker) in self._steps:
            self._steps.remove(str(worker))
            yield StepFinishedEvent(step_name=str(worker))
        yield CustomEvent(name=AGLOOM_EVENT, value=_jsonable(data))

    def _message(self, message: BaseMessage) -> Iterator[BaseEvent]:
        if isinstance(message, ToolMessage):
            yield from self._close_message()
            self.tool_results += 1
            yield ToolCallResultEvent(
                message_id=message.id or _id("tool"),
                tool_call_id=message.tool_call_id,
                content=message.text or "(no output)",
                role="tool",
                metadata={"status": message.status},
            )
            return
        if not isinstance(message, AIMessage | AIMessageChunk):
            return
        message_id = message.id or _id("msg")
        if self._current != message_id:
            yield from self._close_message()
            self._current = message_id
        yield from self._tool_calls(message, message_id)
        text = message.text
        if not text:
            return
        if self._text is None:
            self._text = message_id
            yield TextMessageStartEvent(message_id=message_id, role="assistant")
        self.texts[message_id] = self.texts.get(message_id, "") + text
        yield TextMessageContentEvent(message_id=message_id, delta=text)

    def _tool_calls(self, message: AIMessage, message_id: str) -> Iterator[BaseEvent]:
        if isinstance(message, AIMessageChunk):
            chunks = [
                (c.get("index") or 0, c.get("id"), c.get("name"), c.get("args") or "")
                for c in message.tool_call_chunks
            ]
        else:
            chunks = [
                (i, c.get("id"), c["name"], json.dumps(c["args"]))
                for i, c in enumerate(message.tool_calls)
            ]
        for index, call_id, name, args in chunks:
            key = (message_id, index)
            if key not in self._calls:
                if not name or name not in self._tools:
                    continue
                call_id = call_id or _id("call")
                self._calls[key] = call_id
                self._open_calls.append(call_id)
                yield ToolCallStartEvent(
                    tool_call_id=call_id,
                    tool_call_name=name,
                    parent_message_id=message_id,
                )
            if args:
                yield ToolCallArgsEvent(tool_call_id=self._calls[key], delta=args)

    def _close_message(self) -> Iterator[BaseEvent]:
        self._current = None
        if self._text is not None:
            yield TextMessageEndEvent(message_id=self._text)
            self._text = None
        while self._open_calls:
            yield ToolCallEndEvent(tool_call_id=self._open_calls.pop(0))


def _jsonable(data: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(data, default=str))
