"""Process resources: database pools, the checkpointer, agentbarrier, MCP, and jobs."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from agentbarrier.runtime import PostgresRuntimeStore, RuntimeStore
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from mcp_capability_router import MCPRuntime, ResiliencePolicy, RuntimeConfig
from procrastinate import App
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from ..config import EvidenceSettings
from ..db import MIGRATE_HINT, job_connector, missing_platform_schema
from ..jobs import create_job_app
from ..observability import AppTelemetry, process_telemetry
from .agent import WorkspaceRefreshSource, chat_model
from .jobs import RUNNER_CONTEXT
from .mcp import mcp_servers, register_servers
from .policy import ApprovalDesk, load_policy
from .runner import EvidenceRunner, RunServices
from .store import EvidenceStore, Repository


@dataclass
class ApiResources:
    """What the API process needs: runs, the job queue, and reviewer decisions."""

    store: Repository
    jobs: App
    approvals: ApprovalDesk


@asynccontextmanager
async def open_api_resources(
    settings: EvidenceSettings, *, jobs: App | None = None
) -> AsyncIterator[ApiResources]:
    """Open the store, the job queue, and the approval desk; verify every schema.

    `jobs` is the process's shared, already open job app; without it the
    Evidence area opens its own.
    """
    dsn = settings.require_database()
    async with AsyncExitStack() as stack:
        store = EvidenceStore(dsn)
        missing = await store.verify_schema()
        missing |= await missing_platform_schema(dsn)
        if missing:
            raise RuntimeError(
                "Evidence schema is missing: "
                + ", ".join(sorted(missing))
                + f". {MIGRATE_HINT}"
            )
        await store.open()
        stack.push_async_callback(store.close)
        if jobs is None:
            jobs = create_job_app(job_connector(dsn), settings)
            await stack.enter_async_context(jobs.open_async())
        barrier = await asyncio.to_thread(
            PostgresRuntimeStore, dsn, schema=settings.barrier_schema
        )
        stack.callback(barrier.close)
        yield ApiResources(
            store=store,
            jobs=jobs,
            approvals=ApprovalDesk(
                barrier, require_separate_approver=settings.require_separate_approver
            ),
        )


@dataclass
class WorkerRuntime:
    """A worker's runner and the job app it serves."""

    jobs: App
    runner: EvidenceRunner
    telemetry: AppTelemetry
    settings: EvidenceSettings

    async def run(self, **options: Any) -> None:
        """Process evidence jobs until the worker is stopped."""
        await self.jobs.run_worker_async(
            queues=[self.settings.queue],
            concurrency=self.settings.worker_concurrency,
            additional_context={RUNNER_CONTEXT: self.runner},
            **options,
        )


@asynccontextmanager
async def open_worker_runtime(
    settings: EvidenceSettings,
    *,
    store: Repository | None = None,
    jobs: App | None = None,
    barrier: RuntimeStore | None = None,
    model_factory: Callable[[], BaseChatModel] | None = None,
    servers: Mapping[str, Any] | None = None,
    telemetry: AppTelemetry | None = None,
) -> AsyncIterator[WorkerRuntime]:
    """Open everything a worker needs to execute and resume runs.

    `servers` maps MCP server IDs to `RegisterServerRequest` targets; by
    default the deployment's stdio servers from `mcp_servers()`. Each server's
    capabilities are discovered when it is registered (`register_servers`).
    """
    dsn = settings.require_database()
    async with AsyncExitStack() as stack:
        if store is None:
            evidence = EvidenceStore(dsn)
            missing = await evidence.verify_schema() | await missing_platform_schema(
                dsn
            )
            if missing:
                raise RuntimeError(
                    "Evidence schema is missing: "
                    + ", ".join(sorted(missing))
                    + f". {MIGRATE_HINT}"
                )
            await evidence.open()
            stack.push_async_callback(evidence.close)
            store = evidence
        if jobs is None:
            jobs = create_job_app(
                job_connector(dsn, max_size=settings.worker_concurrency + 3), settings
            )
            await stack.enter_async_context(jobs.open_async())
        if barrier is None:
            barrier = await asyncio.to_thread(
                PostgresRuntimeStore, dsn, schema=settings.barrier_schema
            )
            stack.callback(barrier.close)
        pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
            dsn,
            min_size=1,
            max_size=settings.worker_concurrency + 2,
            open=False,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
            },
        )
        await pool.open()
        stack.push_async_callback(pool.close)
        mcp = await stack.enter_async_context(
            MCPRuntime(
                RuntimeConfig(
                    max_concurrency=4,
                    resilience=ResiliencePolicy(operation_timeout=45.0),
                )
            )
        )
        await register_servers(mcp, mcp_servers() if servers is None else servers)
        if telemetry is None:
            telemetry = process_telemetry("worker")
        runner = EvidenceRunner(
            RunServices(
                store=store,
                checkpointer=AsyncPostgresSaver(pool),
                barrier=barrier,
                policy=load_policy(settings.policy_file),
                telemetry=telemetry,
                model_factory=model_factory or chat_model,
                mcp=mcp,
                refresh_source=WorkspaceRefreshSource(),
            )
        )
        yield WorkerRuntime(
            jobs=jobs, runner=runner, telemetry=telemetry, settings=settings
        )
