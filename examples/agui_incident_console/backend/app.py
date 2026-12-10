"""HTTP transport: AG-UI runs over SSE, plus thread creation and fleet state."""

from __future__ import annotations

import os
import tempfile
from collections.abc import AsyncGenerator
from contextlib import ExitStack, aclosing, asynccontextmanager
from pathlib import Path
from typing import Any

from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder
from backend.console import ConsoleError, ConsoleRun, IncidentConsole, ModelFactory
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI


def chat_model() -> BaseChatModel:
    key = os.getenv("EXPLABS_API_KEY")
    if not key:
        raise RuntimeError("EXPLABS_API_KEY is required to run the incident agent")
    return ChatOpenAI(
        model=os.getenv("EXPLABS_MODEL", "gpt-5.6-luna"),
        base_url=os.getenv("EXPLABS_BASE_URL", "https://api.experientiallabs.ai/v1"),
        api_key=key,
        timeout=90,
        max_retries=1,
        use_responses_api=False,
    )


def state_dir() -> Path:
    path = Path(os.getenv("INCIDENT_CONSOLE_STATE_DIR", ".state"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def create_app(
    model_factory: ModelFactory = chat_model,
    *,
    adaptive: bool = True,
    state: Path | None = None,
) -> FastAPI:
    holder: dict[str, IncidentConsole] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        with ExitStack() as stack:
            if state is not None:
                directory = state
            elif os.getenv("INCIDENT_CONSOLE_STATE_DIR"):
                directory = state_dir()
            else:
                directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            directory.mkdir(parents=True, exist_ok=True)
            console = IncidentConsole(
                model_factory, state_dir=directory, adaptive=adaptive
            )
            holder["console"] = console
            try:
                yield
            finally:
                await console.close()

    app = FastAPI(title="AG-UI Incident Console", version="1.0.0", lifespan=lifespan)

    def console() -> IncidentConsole:
        return holder["console"]

    @app.exception_handler(ConsoleError)
    async def user_error(_: Request, error: ConsoleError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/threads", status_code=201)
    async def create_thread() -> dict[str, str]:
        return {"threadId": console().create_thread()}

    @app.get("/api/state")
    async def fleet_state() -> dict[str, Any]:
        return console().fleet.snapshot()

    async def admit_run(run: RunAgentInput) -> AsyncGenerator[ConsoleRun, None]:
        admitted = await console().start(run)
        try:
            async with aclosing(admitted.events):
                yield admitted
        finally:
            admitted.release()

    admitted_run = Depends(admit_run, scope="request")

    @app.post("/api/agent")
    async def run_agent(
        request: Request, admitted: ConsoleRun = admitted_run
    ) -> StreamingResponse:
        encoder = EventEncoder(accept=request.headers.get("accept"))

        async def body() -> AsyncGenerator[str, None]:
            async for event in admitted.events:
                yield encoder.encode(event)

        return StreamingResponse(
            body(),
            media_type=encoder.get_content_type(),
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()
