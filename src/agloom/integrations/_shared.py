"""Helpers shared by the ecosystem integrations."""

from __future__ import annotations

import threading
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


def sync_unsupported(component: str) -> ConfigurationError:
    """Return the error raised when an asynchronous integration runs synchronously."""
    return ConfigurationError(
        f"{component} is asynchronous; run the agent with ainvoke, astream, "
        "or ainvoke_loop"
    )


class BoundedCache[V]:
    """A small, thread-safe least-recently-used cache keyed by text.

    One middleware instance serves every concurrent invocation of an agent, so
    lookup, promotion, insertion, and eviction happen under one lock.
    """

    def __init__(self, size: int) -> None:
        if size < 1:
            raise ConfigurationError("cache_size must be at least 1")
        self._size = size
        self._items: OrderedDict[str, V] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def get(self, key: str) -> V | None:
        """Return the cached value, if any, and mark it as recently used."""
        with self._lock:
            value = self._items.get(key)
            if value is not None:
                self._items.move_to_end(key)
            return value

    def put(self, key: str, value: V) -> None:
        """Store a value, evicting the least recently used one when full."""
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)

    def clear(self) -> None:
        """Remove every cached value."""
        with self._lock:
            self._items.clear()
