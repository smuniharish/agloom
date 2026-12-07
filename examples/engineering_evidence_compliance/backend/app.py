"""HTTP API of Engineering Evidence and Compliance.

Compliance audits are served under `/api/compliance` and change investigations
under `/api/changes`; `/api/health` reports on both.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .auth import Authenticator
from .changes import api as changes_api
from .common import ApiError
from .compliance import api as compliance_api
from .runtime import Runtime, production_runtime

RuntimeFactory = Callable[[], AbstractAsyncContextManager[Runtime]]


def create_app(runtime_factory: RuntimeFactory = production_runtime) -> FastAPI:
    """Create the API; the runtime starts and stops with the application."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with runtime_factory() as runtime:
            app.state.runtime = runtime
            app.state.authenticator = Authenticator(runtime.settings.credentials)
            yield

    app = FastAPI(
        title="Engineering Evidence and Compliance",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.exception_handler(ApiError)
    async def api_error(request: Request, error: ApiError) -> JSONResponse:
        del request
        return JSONResponse({"detail": error.detail}, status_code=error.status)

    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        runtime: Runtime = request.app.state.runtime
        configured = (
            runtime.compliance.agent is not None and runtime.changes.agent is not None
        )
        return {
            "status": "ok" if configured else "unconfigured",
            "model_configured": configured,
            "observability": runtime.telemetry.status(),
            "compliance": await compliance_api.health(runtime.compliance),
            "changes": await changes_api.health(runtime.changes),
        }

    app.include_router(compliance_api.router)
    app.include_router(changes_api.router)
    return app


app = create_app()
