"""The worker: `python -m backend.worker`.

One procrastinate worker serves both areas' queues. Product jobs build agents
with the PostgreSQL checkpointer, the agentbarrier policy store, and the
process-wide Playwright MCP runtime; Evidence jobs run the evidence loop with
its MCP servers. Each area keeps its own locks, retries, and stalled-job
recovery.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from .config import AppSettings
from .evidence.jobs import RUNNER_CONTEXT
from .evidence.runtime import WorkerRuntime, open_worker_runtime
from .jobs import open_job_app
from .observability import process_telemetry
from .product.jobs import RUN_QUEUE
from .product.services import StudioServices, open_services


async def run_worker(
    product: StudioServices | None = None,
    *,
    evidence: WorkerRuntime | None = None,
    name: str = "studio-worker",
    install_signal_handlers: bool = True,
    wait: bool = True,
) -> None:
    """Process jobs until stopped (or until the queues are empty with `wait=False`).

    Serves the Product queue when `product` is given and the Evidence queue
    when `evidence` is given; both must share one job app.
    """
    if product is None and evidence is None:
        raise ValueError("a worker needs at least one area")
    if product is None:
        assert evidence is not None
        await evidence.run(
            name=name, wait=wait, install_signal_handlers=install_signal_handlers
        )
        return
    app = product.jobs.app
    queues = [RUN_QUEUE]
    context: dict[str, Any] = {"services": product}
    if evidence is not None:
        if evidence.jobs is not app:
            raise ValueError("both areas must share one job app")
        queues.append(evidence.settings.queue)
        context[RUNNER_CONTEXT] = evidence.runner
    settings = product.settings
    await app.run_worker_async(
        queues=queues,
        name=name,
        concurrency=settings.worker_concurrency,
        wait=wait,
        fetch_job_polling_interval=settings.worker_poll_interval,
        abort_job_polling_interval=settings.worker_poll_interval,
        shutdown_graceful_timeout=settings.shutdown_grace_seconds,
        additional_context=context,
        install_signal_handlers=install_signal_handlers,
    )


def event_loop_factory() -> type[asyncio.AbstractEventLoop] | None:
    """psycopg's asynchronous driver needs a selector event loop on Windows."""
    return asyncio.SelectorEventLoop if os.name == "nt" else None


async def serve() -> None:
    settings = AppSettings.from_env()
    if settings.product.validation_executor_url is None:
        raise RuntimeError(
            "VALIDATION_EXECUTOR_URL must configure an isolated validator"
        )
    telemetry = process_telemetry("worker", database_url=settings.database_url)
    try:
        async with (
            open_job_app(
                settings.database_url,
                settings.evidence,
                max_connections=settings.product.worker_concurrency + 3,
            ) as jobs,
            open_services(
                settings.product,
                run_agents=True,
                component="worker",
                jobs=jobs,
                telemetry=telemetry,
            ) as product,
            open_worker_runtime(
                settings.evidence, jobs=jobs, telemetry=telemetry
            ) as evidence,
        ):
            await run_worker(product, evidence=evidence, name=settings.worker_name)
    finally:
        telemetry.shutdown()


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    asyncio.run(serve(), loop_factory=event_loop_factory())


if __name__ == "__main__":
    main()
