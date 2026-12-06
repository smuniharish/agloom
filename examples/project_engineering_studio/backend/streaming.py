"""Server-Sent Events helpers shared by both areas' run event streams."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from typing import Any

from fastapi.responses import StreamingResponse

KEEP_ALIVE = ": keep-alive\n\n"
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def encode_event(event: Mapping[str, Any]) -> str:
    """One SSE frame; the event's `id` lets clients resume with `Last-Event-ID`."""
    identifier = f"id: {event['id']}\n" if "id" in event else ""
    return f"{identifier}data: {json.dumps(dict(event), default=str)}\n\n"


def event_stream_response(frames: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        frames, media_type="text/event-stream", headers=dict(SSE_HEADERS)
    )
