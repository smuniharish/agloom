from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest
from backend.conversations import Conversations
from fastapi import HTTPException


def test_capacity_evicts_least_recently_used_idle_conversation() -> None:
    async def scenario() -> None:
        evicted: list[UUID] = []
        registry = Conversations[list[str]](2, on_evict=evicted.append)
        first, second, third = uuid4(), uuid4(), uuid4()
        async with registry.use(first, list):
            pass
        async with registry.use(second, list):
            pass
        async with registry.use(first):
            pass
        async with registry.use(third, list):
            pass
        assert evicted == [second]
        assert first in registry
        assert third in registry
        assert len(registry) == 2

    asyncio.run(scenario())


def test_in_use_conversations_are_never_evicted() -> None:
    async def scenario() -> None:
        registry = Conversations[list[str]](1)
        busy = uuid4()
        async with registry.use(busy, list):
            with pytest.raises(HTTPException) as error:
                async with registry.use(uuid4(), list):
                    pass
            assert error.value.status_code == 503
        assert busy in registry

    asyncio.run(scenario())


def test_failed_first_request_does_not_keep_the_conversation() -> None:
    async def scenario() -> None:
        registry = Conversations[list[str]](5)
        created = uuid4()
        with pytest.raises(RuntimeError):
            async with registry.use(created, list):
                raise RuntimeError("model unavailable")
        assert created not in registry
        with pytest.raises(HTTPException) as error:
            async with registry.use(uuid4()):
                pass
        assert error.value.status_code == 404

    asyncio.run(scenario())
