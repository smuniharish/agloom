"""Process-wide services, opened by the API lifespan and by the worker."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from agentbarrier.errors import RuntimeStoreError
from agentbarrier.runtime import PostgresRuntimeStore, RuntimePolicy, RuntimeStore
from agloom import Observer
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from mcp_capability_router import MCPRuntime
from procrastinate import App, PsycopgConnector
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from ..config import EvidenceSettings, ProductSettings
from ..db import MIGRATE_HINT
from ..jobs import create_job_app
from ..observability import AppTelemetry, start_telemetry
from .governance import load_policy
from .jobs import JobQueue
from .mcp import open_mcp_runtime, playwright_server
from .safety import ExecutionBoundary, RemoteExecutionBoundary
from .store import StudioStore
from .streaming import RunEventBroker


@dataclass
class StudioServices:
    """Everything a request handler or a run job needs, owned by one process."""

    settings: ProductSettings
    store: Any
    events: RunEventBroker
    jobs: JobQueue
    policy: RuntimePolicy
    policy_store: RuntimeStore
    observers: tuple[Observer, ...] = ()
    checkpointer: BaseCheckpointSaver[Any] | None = None
    mcp: MCPRuntime | None = None
    model_factory: Callable[[], BaseChatModel] | None = None
    execution_boundary: ExecutionBoundary | None = None
    background: set[asyncio.Task[Any]] = field(default_factory=set)


def chat_model(settings: ProductSettings) -> BaseChatModel:
    """The Experiential Labs chat model; the key is read from the environment only."""
    key = os.getenv("EXPLABS_API_KEY")
    if not key:
        raise RuntimeError("EXPLABS_API_KEY is required")
    return ChatOpenAI(
        model=settings.model,
        api_key=key,
        base_url=settings.model_base_url,
        timeout=120,
        max_retries=2,
        use_responses_api=False,
    )


@asynccontextmanager
async def _checkpointer(
    database_url: str, *, enabled: bool
) -> AsyncIterator[BaseCheckpointSaver[Any] | None]:
    """LangGraph's saver on its own pool: it requires autocommit connections."""
    if not enabled:
        yield None
        return
    async with AsyncConnectionPool(
        database_url,
        max_size=10,
        open=False,
        check=AsyncConnectionPool.check_connection,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    ) as pool:
        yield AsyncPostgresSaver(pool)


@asynccontextmanager
async def open_services(
    settings: ProductSettings,
    *,
    run_agents: bool,
    component: str = "api",
    jobs: App | None = None,
    telemetry: AppTelemetry | None = None,
) -> AsyncIterator[StudioServices]:
    """Open the database pools, queue, policy store, and (for workers) the agent runtime.

    `component` (`api` or `worker`) distinguishes this process's telemetry.
    `jobs` and `telemetry` are the process's shared, already open job app and
    telemetry; without them the Product area opens (and closes) its own.
    Fails fast with migration guidance when any schema is missing; this
    process never creates or alters schema.
    """
    async with AsyncExitStack() as stack:
        # Run admission and its job commit in one transaction on this pool.
        pool = await stack.enter_async_context(
            AsyncConnectionPool(
                settings.database_url,
                min_size=1,
                max_size=10,
                open=False,
                check=AsyncConnectionPool.check_connection,
            )
        )
        store = StudioStore(settings.database_url, async_pool=pool)
        missing = store.verify_schema()
        if missing:
            raise RuntimeError(
                "Product schema is missing: "
                + ", ".join(sorted(missing))
                + f". {MIGRATE_HINT}"
            )
        store.open()
        stack.callback(store.close)
        try:
            policy_store = PostgresRuntimeStore(
                settings.database_url, schema=settings.policy_schema
            )
        except RuntimeStoreError as error:
            raise RuntimeError(
                f"the agentbarrier schema {settings.policy_schema!r} is unavailable; "
                f"{MIGRATE_HINT}"
            ) from error
        stack.callback(policy_store.close)
        if jobs is None:
            # A fresh connector per lifetime: procrastinate keeps an external pool
            # referenced after closing, so a reused connector would hold a closed pool.
            jobs = create_job_app(
                PsycopgConnector(), EvidenceSettings(database_url=settings.database_url)
            )
            await stack.enter_async_context(jobs.open_async(pool=pool))
        if telemetry is None:
            telemetry = start_telemetry(component, database_url=settings.database_url)
            stack.callback(telemetry.shutdown)
        server = (
            playwright_server(
                output_dir=settings.projects_root / ".playwright-mcp",
                executable_path=settings.playwright_executable,
                browser=settings.playwright_browser,
            )
            if run_agents and settings.browser_validation
            else None
        )
        saver = await stack.enter_async_context(
            _checkpointer(settings.database_url, enabled=run_agents)
        )
        mcp = await stack.enter_async_context(open_mcp_runtime(server))
        yield StudioServices(
            settings=settings,
            store=store,
            events=RunEventBroker(store),
            jobs=JobQueue(jobs),
            policy=load_policy(settings.policy_file, settings.preview_url),
            policy_store=policy_store,
            observers=telemetry.observers,
            checkpointer=saver,
            mcp=mcp,
            model_factory=(lambda: chat_model(settings)) if run_agents else None,
            execution_boundary=(
                RemoteExecutionBoundary(
                    settings.validation_executor_url, settings.projects_root
                )
                if settings.validation_executor_url
                else None
            ),
        )
