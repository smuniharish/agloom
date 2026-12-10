"""Server-Sent Events helpers shared by both areas' run event streams."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Mapping
from typing import Any

from anyio import CancelScope
from fastapi.responses import StreamingResponse
from starlette.types import Send

KEEP_ALIVE = ": keep-alive\n\n"
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def encode_event(event: Mapping[str, Any]) -> str:
    """One SSE frame; the event's `id` lets clients resume with `Last-Event-ID`."""
    identifier = f"id: {event['id']}\n" if "id" in event else ""
    return f"{identifier}data: {json.dumps(dict(event), default=str)}\n\n"


class _EventStreamResponse(StreamingResponse):
    def __init__(self, frames: AsyncGenerator[str, None]) -> None:
        self._frames = frames
        super().__init__(frames, media_type="text/event-stream", headers=SSE_HEADERS)

    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            # ASGI 2.3 streams in a cancellable child task. Close in that task
            # so the evidence iterator can reset its context variable.
            with CancelScope(shield=True):
                await self._frames.aclose()


def event_stream_response(frames: AsyncGenerator[str, None]) -> StreamingResponse:
    return _EventStreamResponse(frames)
