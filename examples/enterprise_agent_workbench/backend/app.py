"""FastAPI entry point that mounts the knowledge, support, and RCA areas."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.chatbot.service import DrafterFactory, SupportArea, make_drafter
from backend.chatbot.store import Store
from backend.knowledge.index import KnowledgeBase
from backend.knowledge.service import AgentFactory, KnowledgeArea, make_agent
from backend.model import model_configured
from backend.observability import observability_status, start_telemetry
from backend.rca.service import AnalystFactory, RcaArea, make_analyst
from backend.rca.store import IncidentStore
from backend.runtime import Area


def create_app(
    *,
    knowledge: KnowledgeBase | None = None,
    agent_factory: AgentFactory = make_agent,
    support_store: Store | None = None,
    drafter_factory: DrafterFactory = make_drafter,
    incidents: IncidentStore | None = None,
    analyst_factory: AnalystFactory = make_analyst,
) -> FastAPI:
    areas: tuple[Area, ...] = (
        KnowledgeArea(knowledge, agent_factory),
        SupportArea(support_store, drafter_factory),
        RcaArea(incidents, analyst_factory),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        telemetry = start_telemetry()
        started: list[Area] = []
        try:
            for area in areas:
                area.start(telemetry)
                started.append(area)
            yield
        finally:
            for area in reversed(started):
                await area.close()
            telemetry.shutdown()

    app = FastAPI(
        title="Enterprise Agent Workbench", version="1.0.0", lifespan=lifespan
    )
    origins = [
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "").split(",")
        if origin.strip()
    ]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "X-Review-Token"],
        )

    @app.get("/api/health")
    def health() -> dict[str, object]:
        configured = model_configured()
        reports = {area.key: area.health() for area in areas}
        features = dict.fromkeys(feature for area in areas for feature in area.features)
        return {
            "status": "ok" if configured else "unconfigured",
            "model_configured": configured,
            "agloom_features": list(features),
            "observability": observability_status(),
            "areas": reports,
        }

    for area in areas:
        app.include_router(area.router)
    return app


app = create_app()
