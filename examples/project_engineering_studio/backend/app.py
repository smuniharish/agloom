"""The HTTP API of both areas: `uvicorn backend.app:app_factory --factory`.

* `/api/health` and `/api/ready` are public; every other route requires an
  OIDC bearer token whose tenant scopes all data access.
* `/api/product/...`: projects, tasks, bounded build runs, release approvals.
* `/api/evidence/...`: evidence runs, live events, reviewer decisions.

Runs execute in the worker (`python -m backend.worker`). With
`WORKER_IN_API=true` the lifespan also runs one worker for both areas in this
process.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Coroutine, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from procrastinate import App

from .auth import Authenticator, OIDCAuthenticator, principal_scope
from .config import DEFAULT_CORS_ORIGIN, AppSettings, EvidenceSettings
from .evidence import api as evidence_api
from .evidence.policy import load_policy as load_evidence_policy
from .evidence.runtime import (
    ApiResources,
    WorkerRuntime,
    open_api_resources,
    open_worker_runtime,
)
from .evidence.streaming import RunEventBroker as EvidenceEventBroker
from .jobs import open_job_app
from .observability import AppTelemetry, observability_status, process_telemetry
from .product import api as product_api
from .product.services import StudioServices, open_services
from .worker import run_worker

_LOGGER = logging.getLogger(__name__)
_PUBLIC_PATHS = frozenset({"/api/health", "/api/ready"})
ServicesFactory = Callable[[], AbstractAsyncContextManager[StudioServices]]


def create_app(
    *,
    settings: AppSettings | None = None,
    product: ServicesFactory | None = None,
    evidence: EvidenceSettings | None = None,
    evidence_resources: ApiResources | None = None,
    authenticator: Authenticator | None = None,
    cors_origins: Sequence[str] = (DEFAULT_CORS_ORIGIN,),
) -> FastAPI:
    """Create the API.

    With `settings`, both areas open from PostgreSQL and share one job app and
    one set of telemetry providers. Tests mount one area instead: `product`
    opens the Product services, and `evidence` (optionally with in-memory
    `evidence_resources`) opens the Evidence area.
    """
    if settings is None and product is None and evidence is None:
        raise ValueError("create_app needs settings or at least one area")
    token_authenticator = authenticator or OIDCAuthenticator()
    evidence_settings = settings.evidence if settings is not None else evidence
    origins = settings.cors_origins if settings is not None else tuple(cors_origins)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        token_authenticator.verify_configuration()
        async with AsyncExitStack() as stack:
            jobs: App | None = None
            telemetry: AppTelemetry | None = None
            if settings is not None or evidence_settings is not None:
                # An in-process worker shares this process's telemetry.
                telemetry = process_telemetry(
                    "api",
                    database_url=settings.database_url if settings else None,
                )
                stack.callback(telemetry.shutdown)
            if settings is not None:
                jobs = await stack.enter_async_context(
                    open_job_app(
                        settings.database_url, settings.evidence, max_connections=10
                    )
                )
            services: StudioServices | None = None
            if product is not None:
                services = await stack.enter_async_context(product())
            elif settings is not None:
                services = await stack.enter_async_context(
                    open_services(
                        settings.product,
                        run_agents=settings.worker_in_api,
                        jobs=jobs,
                        telemetry=telemetry,
                    )
                )
            app.state.product = services
            area: evidence_api.EvidenceArea | None = None
            if evidence_settings is not None:
                assert telemetry is not None
                resources = evidence_resources or await stack.enter_async_context(
                    open_api_resources(evidence_settings, jobs=jobs)
                )
                area = evidence_api.EvidenceArea(
                    settings=evidence_settings,
                    resources=resources,
                    broker=EvidenceEventBroker(resources.store),
                    policy=load_evidence_policy(evidence_settings.policy_file),
                    metrics=telemetry.metrics,
                )
            app.state.evidence = area
            worker = await _embedded_worker(stack, services, area, telemetry)
            if worker is not None:
                task = asyncio.create_task(worker)
                stack.push_async_callback(_stop_task, task)
            yield

    app = FastAPI(
        title="Long-Running Project Engineering Studio",
        version="3.0.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def require_authentication(request: Request, call_next: Any) -> Any:
        if request.url.path in _PUBLIC_PATHS or request.method == "OPTIONS":
            return await call_next(request)
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            return JSONResponse(
                {"detail": "bearer token required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            principal = token_authenticator.authenticate(authorization[7:].strip())
        except HTTPException as exc:
            return JSONResponse(
                {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
            )
        request.state.principal = principal
        with principal_scope(principal):
            return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(origins),
        allow_methods=["GET", "POST"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "Last-Event-ID",
        ],
    )

    @app.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        body: dict[str, Any] = {
            "status": "ok",
            "observability": observability_status(),
        }
        services: StudioServices | None = request.app.state.product
        if services is not None:
            body["product"] = product_api.health(services)
        area: evidence_api.EvidenceArea | None = request.app.state.evidence
        if area is not None:
            body["evidence"] = {"runs_agents": area.settings.worker_in_api}
        return body

    @app.get("/api/ready")
    async def ready(request: Request) -> dict[str, str]:
        try:
            if request.app.state.product is not None:
                await product_api.ready(request.app.state.product)
            if request.app.state.evidence is not None:
                await evidence_api.ready(request.app.state.evidence)
        except Exception as exc:
            _LOGGER.warning("readiness failed: %s", type(exc).__name__)
            raise HTTPException(503, "database unavailable") from exc
        return {"status": "ready"}

    if settings is not None or product is not None:
        app.include_router(product_api.create_router())
    if evidence_settings is not None:
        app.include_router(evidence_api.create_router(lambda: app.state.evidence))
    return app


async def _embedded_worker(
    stack: AsyncExitStack,
    services: StudioServices | None,
    area: evidence_api.EvidenceArea | None,
    telemetry: AppTelemetry | None,
) -> Coroutine[Any, Any, None] | None:
    """The coroutine of this process's worker, or `None` without `WORKER_IN_API`."""
    product_worker = (
        services if services and services.settings.embedded_worker else None
    )
    evidence_worker: WorkerRuntime | None = None
    if area is not None and area.settings.worker_in_api:
        resources = area.resources
        evidence_worker = await stack.enter_async_context(
            open_worker_runtime(
                area.settings,
                store=resources.store,
                jobs=resources.jobs,
                barrier=resources.approvals.store,
                telemetry=telemetry,
            )
        )
    if product_worker is None and evidence_worker is None:
        return None
    return run_worker(
        product_worker, evidence=evidence_worker, install_signal_handlers=False
    )


async def _stop_task(task: asyncio.Task[Any]) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def app_factory() -> FastAPI:
    """Uvicorn factory: `uvicorn backend.app:app_factory --factory`."""
    return create_app(settings=AppSettings.from_env())
