"""Bounded, least-recently-used registry of per-conversation state."""

from __future__ import annotations

import asyncio
from collections import Counter, OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import HTTPException


class Conversations[T]:
    """Per-conversation state, each guarded by its own lock.

    At capacity a new conversation evicts the least recently used conversation
    that no request is using; when every conversation is in use the request
    gets 503. A conversation created by a failed request is not kept.
    """

    def __init__(
        self, capacity: int, on_evict: Callable[[UUID], None] | None = None
    ) -> None:
        self.capacity = capacity
        self._on_evict = on_evict
        self._entries: OrderedDict[UUID, T] = OrderedDict()
        self._locks: dict[UUID, asyncio.Lock] = {}
        self._users: Counter[UUID] = Counter()
        self._registry = asyncio.Lock()

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, conversation_id: object) -> bool:
        return conversation_id in self._entries

    @asynccontextmanager
    async def use(
        self, conversation_id: UUID, create: Callable[[], T] | None = None
    ) -> AsyncIterator[T]:
        """Hold a conversation's lock, creating it with `create` when it is new."""
        async with self._registry:
            created = conversation_id not in self._entries
            if created:
                if create is None:
                    raise HTTPException(404, "Conversation not found")
                if len(self._entries) >= self.capacity:
                    self._evict_idle()
                self._entries[conversation_id] = create()
                self._locks[conversation_id] = asyncio.Lock()
            self._entries.move_to_end(conversation_id)
            self._users[conversation_id] += 1
            lock = self._locks[conversation_id]
        failed = True
        try:
            async with lock:
                yield self._entries[conversation_id]
            failed = False
        finally:
            self._users[conversation_id] -= 1
            if self._users[conversation_id] <= 0:
                del self._users[conversation_id]
            if failed and created:
                self._remove(conversation_id)

    def _evict_idle(self) -> None:
        victim = next(
            (cid for cid in self._entries if not self._users[cid]),
            None,
        )
        if victim is None:
            raise HTTPException(503, "Conversation capacity reached")
        self._remove(victim)

    def _remove(self, conversation_id: UUID) -> None:
        if conversation_id not in self._entries:
            return
        del self._entries[conversation_id]
        del self._locks[conversation_id]
        if self._on_evict is not None:
            self._on_evict(conversation_id)
