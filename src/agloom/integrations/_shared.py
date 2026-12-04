"""Helpers shared by the ecosystem integrations."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import BaseMessage

from agloom.errors import ConfigurationError


def latest_human_text(messages: Sequence[Any]) -> str:
    """Return the text of the latest human message, or an empty string."""
    for message in reversed(messages):
        if isinstance(message, BaseMessage) and message.type == "human":
            return message.text.strip()
    return ""


def async_only(component: str) -> ConfigurationError:
    """Return the error raised when an asynchronous integration runs synchronously."""
    return ConfigurationError(
        f"{component} is asynchronous; run the agent with ainvoke, astream, "
        "or ainvoke_loop"
    )


class BoundedCache[V]:
    """A small least-recently-used cache keyed by text."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._items: OrderedDict[str, V] = OrderedDict()

    def get(self, key: str) -> V | None:
        """Return the cached value, if any, and mark it as recently used."""
        value = self._items.get(key)
        if value is not None:
            self._items.move_to_end(key)
        return value

    def put(self, key: str, value: V) -> None:
        """Store a value, evicting the least recently used one when full."""
        self._items[key] = value
        self._items.move_to_end(key)
        if len(self._items) > self._size:
            self._items.popitem(last=False)
