"""The procrastinate app shared by both areas.

One queue database and one worker process serve the Product area's
`studio-runs` queue and the Evidence area's queue; each area keeps its own task
names, locks, retry strategy, and stalled-job recovery.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from procrastinate import App
from procrastinate.connector import BaseConnector

from .config import EvidenceSettings
from .db import job_connector
from .evidence.jobs import register_evidence_tasks
from .product.jobs import RUN_QUEUE, register_product_tasks


def create_job_app(connector: BaseConnector, evidence: EvidenceSettings) -> App:
    """Create the procrastinate app with both areas' tasks."""
    app = App(connector=connector)
    register_product_tasks(app)
    register_evidence_tasks(app, evidence)
    return app


def queues(evidence: EvidenceSettings) -> list[str]:
    """The queues one worker serves."""
    return [RUN_QUEUE, evidence.queue]


@asynccontextmanager
async def open_job_app(
    database_url: str, evidence: EvidenceSettings, *, max_connections: int
) -> AsyncIterator[App]:
    """Open the process's shared job app on its own connection pool."""
    app = create_job_app(
        job_connector(database_url, max_size=max_connections), evidence
    )
    async with app.open_async():
        yield app
