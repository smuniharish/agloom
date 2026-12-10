"""Evidence run events, streamed as SSE from the persisted, ordered event log."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Mapping
from typing import Any, Protocol
from uuid import UUID

from ..streaming import KEEP_ALIVE, encode_event

# The stream ends on these events; after a reviewer decides, the client
# reconnects with `Last-Event-ID` to follow the resumed run.
STREAM_END = frozenset({"awaiting_approval", "completed", "failed", "cancelled"})
EVENT_PAGE_SIZE = 500


class EventLog(Protocol):
    async def append_event(
        self, run_id: UUID, event_type: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]: ...

    async def read_events(
        self, run_id: UUID, after: int = 0, *, limit: int | None = None
    ) -> list[dict[str, Any]]: ...


class RunEventBroker:
    """Publishes run events and streams them, replaying from `Last-Event-ID`.

    Events are written by the API and by workers in other processes, so the
    stream polls the event log instead of relying on in-process notification.
    """

    def __init__(
        self,
        log: EventLog,
        *,
        poll_interval: float = 0.5,
        keepalive_interval: float = 15.0,
    ) -> None:
        self.log = log
        self.poll_interval = poll_interval
        self.keepalive_interval = keepalive_interval

    async def publish(
        self, run_id: UUID, event_type: str, **payload: Any
    ) -> dict[str, Any]:
        return await self.log.append_event(run_id, event_type, payload)

    async def stream(self, run_id: UUID, after: int = 0) -> AsyncGenerator[str, None]:
        idle = 0.0
        while True:
            events = await self.log.read_events(
                run_id, after=after, limit=EVENT_PAGE_SIZE
            )
            for event in events:
                yield self.encode(event)
                after = int(event["id"])
                if event["type"] in STREAM_END:
                    return
            if events:
                idle = 0.0
                if len(events) == EVENT_PAGE_SIZE:
                    continue
            else:
                idle += self.poll_interval
                if idle >= self.keepalive_interval:
                    idle = 0.0
                    yield KEEP_ALIVE
            await asyncio.sleep(self.poll_interval)

    encode = staticmethod(encode_event)
