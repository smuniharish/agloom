"""HTTP transport for the support desk: A2UI messages over SSE, actions over POST."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from collections.abc import AsyncGenerator
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask

from backend.a2ui import CATALOG_ID, A2uiProtocolError
from backend.desk import DeskError, ModelFactory, SupportDesk, state_dir
from backend.explorer import (
    ExplorerError,
    ExplorerRequest,
    TopologyExplorer,
    catalogue,
)

log = logging.getLogger(__name__)
HEARTBEAT_SECONDS = 15.0


def chat_model() -> BaseChatModel:
    key = os.getenv("EXPLABS_API_KEY")
    if not key:
        raise RuntimeError("EXPLABS_API_KEY is required to run the support agent")
    return ChatOpenAI(
        model=os.getenv("EXPLABS_MODEL", "gpt-5.6-luna"),
        base_url=os.getenv("EXPLABS_BASE_URL", "https://api.experientiallabs.ai/v1"),
        api_key=key,
        timeout=90,
        max_retries=1,
        use_responses_api=False,
    )


class Action(BaseModel):
    """An A2UI v1.0 `action` sent by the renderer."""

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=64)
    surface_id: str = Field(alias="surfaceId", min_length=1, max_length=64)
    source_component_id: str | None = Field(
        default=None, alias="sourceComponentId", max_length=64
    )
    timestamp: str | None = Field(default=None, max_length=64)
    context: dict[str, Any] = Field(default_factory=dict)


class ClientMessage(BaseModel):
    version: Literal["1.0"]
    action: Action


def _sse(message: dict[str, Any]) -> str:
    return f"data: {json.dumps(message, separators=(',', ':'))}\n\n"


def create_app(
    model_factory: ModelFactory = chat_model,
    *,
    adaptive: bool = True,
    state: Path | None = None,
) -> FastAPI:
    holder: dict[str, Any] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        with ExitStack() as stack:
            if state is not None:
                directory = state
            elif os.getenv("SUPPORT_DESK_STATE_DIR"):
                directory = state_dir()
            else:
                directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            directory.mkdir(parents=True, exist_ok=True)
            desk = SupportDesk(model_factory, state_dir=directory, adaptive=adaptive)
            holder["desk"] = desk
            holder["explorer"] = TopologyExplorer(model_factory, desk.book)
            try:
                yield
            finally:
                await desk.close()

    app = FastAPI(title="A2UI Support Desk", version="1.0.0", lifespan=lifespan)

    def desk() -> SupportDesk:
        return holder["desk"]

    def explorer() -> TopologyExplorer:
        return holder["explorer"]

    @app.exception_handler(DeskError)
    @app.exception_handler(ExplorerError)
    async def user_error(_: Request, error: Exception) -> JSONResponse:
        status = getattr(error, "status", 400)
        return JSONResponse({"detail": str(error)}, status_code=status)

    @app.get("/api/health")
    def health() -> dict[str, object]:
        configured = (
            bool(os.getenv("EXPLABS_API_KEY")) or model_factory is not chat_model
        )
        return {
            "status": "ok" if configured else "unconfigured",
            "model_configured": configured,
            "catalog": CATALOG_ID,
            "sessions": desk().sessions,
        }

    @app.post("/api/sessions", status_code=201)
    def create_session() -> dict[str, str]:
        return {"session_id": desk().create_session().id}

    @app.get("/api/sessions/{session_id}")
    def session_status(session_id: str) -> dict[str, object]:
        session = desk().session(session_id)
        active = session.active_run()
        return {"session_id": session.id, "active_run": active and active.surface_id}

    @app.get("/api/sessions/{session_id}/events")
    async def events(session_id: str, request: Request) -> StreamingResponse:
        session = desk().session(session_id)
        subscriber = session.hub.subscribe()

        async def stream() -> AsyncGenerator[str, None]:
            try:
                while not subscriber.closed:
                    try:
                        message = await asyncio.wait_for(
                            subscriber.queue.get(), HEARTBEAT_SECONDS
                        )
                    except TimeoutError:
                        if await request.is_disconnected():
                            break
                        yield ": ping\n\n"
                        continue
                    if message is None:
                        break
                    yield _sse(message)
            finally:
                session.hub.unsubscribe(subscriber)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/sessions/{session_id}/actions", status_code=202)
    async def actions(session_id: str, message: ClientMessage) -> dict[str, str]:
        session = desk().session(session_id)
        action = message.action
        if action.surface_id not in session.hub:
            raise HTTPException(404, "Unknown surface")
        context = dict(action.context)
        context.setdefault("surface", action.surface_id)
        try:
            await desk().handle(session, action.name, context)
        except A2uiProtocolError as error:
            log.exception("The backend produced an invalid A2UI message")
            raise HTTPException(
                500, "The backend produced an invalid A2UI message"
            ) from error
        return {"status": "accepted"}

    @app.get("/api/topologies")
    def topologies() -> dict[str, Any]:
        return catalogue()

    @app.post("/api/explorer/runs")
    async def explore(request: ExplorerRequest) -> StreamingResponse:
        # Validation and agent creation happen before the stream starts, so an
        # unsupported combination is a 4xx response rather than a stream error.
        admitted = explorer().prepare(request)

        async def stream() -> AsyncGenerator[str, None]:
            async for record in explorer().run(request, admitted):
                yield json.dumps(record, separators=(",", ":")) + "\n"

        # The background task also releases the run when the client disconnects
        # before the stream starts, so the generator's cleanup never runs.
        return StreamingResponse(
            stream(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            background=BackgroundTask(admitted.close),
        )

    return app


app = create_app()
