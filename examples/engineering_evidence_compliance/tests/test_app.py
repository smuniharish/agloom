"""The composed application: both areas in one API with aggregate health."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from agentbarrier.runtime import SQLiteRuntimeStore
from backend.app import create_app
from backend.runtime import Runtime
from fastapi.testclient import TestClient
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from .doubles import EventLog
from .support import AUDITOR, compose, idle_changes, idle_compliance, make_settings


def test_health_reports_both_areas_and_an_unconfigured_model(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    store = SQLiteRuntimeStore(tmp_path / "agentbarrier.db")

    @asynccontextmanager
    async def runtime() -> AsyncIterator[Runtime]:
        async with compose(
            settings,
            compliance=idle_compliance(store),
            changes=idle_changes(store),
            events=EventLog(),
            metrics=InMemoryMetricReader(),
        ) as started:
            yield started

    try:
        with TestClient(create_app(runtime)) as client:
            health = client.get("/api/health").json()
            audits = client.get("/api/compliance/health").json()
            investigations = client.get("/api/changes/health").json()
            anonymous = client.post(
                "/api/compliance/audits", json={"url": "http://target-site/"}
            )
            refused = client.post(
                "/api/compliance/audits",
                json={"url": "http://target-site/"},
                headers=AUDITOR,
            )
    finally:
        store.close()

    assert health["status"] == "unconfigured"
    assert health["model_configured"] is False
    assert health["compliance"] == audits
    assert health["changes"] == investigations
    assert health["compliance"]["database"] == {"policies": 3}
    assert health["changes"]["database"] == {"documents": 3}
    assert health["observability"] == audits["observability"]
    assert anonymous.status_code == 401
    assert anonymous.headers["www-authenticate"] == "Bearer"
    assert refused.status_code == 503
