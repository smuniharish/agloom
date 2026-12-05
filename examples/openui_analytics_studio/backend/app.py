"""HTTP transport: threads, stored history, and turns streamed as server-sent events."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from backend.studio import AnalyticsStudio, ModelFactory, StudioError
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)


def chat_model() -> BaseChatModel:
    key = os.getenv("EXPLABS_API_KEY")
    if not key:
        raise RuntimeError("EXPLABS_API_KEY is required to run the analytics agent")
    return ChatOpenAI(
        model=os.getenv("EXPLABS_MODEL", "gpt-5.6-luna"),
        base_url=os.getenv("EXPLABS_BASE_URL", "https://api.experientiallabs.ai/v1"),
        api_key=key,
        timeout=120,
        max_retries=1,
        use_responses_api=False,
    )


class Turn(BaseModel):
    content: str = Field(max_length=4_000)
    context: Any = None


def create_app(model_factory: ModelFactory = chat_model) -> FastAPI:
    holder: dict[str, AnalyticsStudio] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        studio = AnalyticsStudio(model_factory)
        holder["studio"] = studio
        try:
            yield
        finally:
            await studio.close()

    app = FastAPI(title="OpenUI Analytics Studio", version="1.0.0", lifespan=lifespan)

    def studio() -> AnalyticsStudio:
        return holder["studio"]

    @app.exception_handler(StudioError)
    async def user_error(_: Request, error: StudioError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    @app.exception_handler(RuntimeError)
    async def unavailable(_: Request, error: RuntimeError) -> JSONResponse:
        log.warning("Agent unavailable: %s", error)
        return JSONResponse({"detail": str(error)}, status_code=503)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/threads", status_code=201)
    async def create_thread() -> dict[str, str]:
        return {"threadId": studio().create_thread()}

    @app.get("/api/threads/{thread_id}")
    async def get_thread(thread_id: str) -> dict[str, Any]:
        return {"threadId": thread_id, "messages": studio().history(thread_id)}

    @app.post("/api/threads/{thread_id}/turns")
    async def run_turn(thread_id: str, turn: Turn) -> StreamingResponse:
        events = studio().start(thread_id, turn.content, turn.context)

        async def body(stream: AsyncIterator[dict[str, Any]]) -> AsyncIterator[str]:
            async for event in stream:
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            body(events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()
