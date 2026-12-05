"""HTTP transport: AG-UI runs over SSE, plus thread creation and stored history."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from ag_ui.core import BaseEvent, RunAgentInput
from ag_ui.encoder import EventEncoder
from backend.desk import AnalyticsDesk, DeskError, ModelFactory
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI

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


def create_app(model_factory: ModelFactory = chat_model) -> FastAPI:
    holder: dict[str, AnalyticsDesk] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        desk = AnalyticsDesk(model_factory)
        holder["desk"] = desk
        try:
            yield
        finally:
            await desk.close()

    app = FastAPI(
        title="OpenUI over AG-UI Analytics", version="1.0.0", lifespan=lifespan
    )

    def desk() -> AnalyticsDesk:
        return holder["desk"]

    @app.exception_handler(DeskError)
    async def user_error(_: Request, error: DeskError) -> JSONResponse:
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
        return {"threadId": desk().create_thread()}

    @app.get("/api/threads/{thread_id}")
    async def get_thread(thread_id: str) -> dict[str, Any]:
        return {"threadId": thread_id, "messages": desk().history(thread_id)}

    @app.post("/api/agent")
    async def run_agent(run: RunAgentInput, request: Request) -> StreamingResponse:
        encoder = EventEncoder(accept=request.headers.get("accept"))
        events = desk().start(run)

        async def body(stream: AsyncIterator[BaseEvent]) -> AsyncIterator[str]:
            async for event in stream:
                yield encoder.encode(event)

        return StreamingResponse(
            body(events),
            media_type=encoder.get_content_type(),
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()
