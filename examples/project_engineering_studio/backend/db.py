"""Database helpers shared by both areas, the API, the worker, and migrations."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Coroutine
from typing import Any

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from procrastinate import PsycopgConnector

# The Alembic head this code expects; the API and the worker refuse to start
# against any other revision.
SCHEMA_REVISION = "0003"
CHECKPOINT_TABLES = frozenset(
    {"checkpoint_migrations", "checkpoints", "checkpoint_blobs", "checkpoint_writes"}
)
MIGRATE_HINT = "Run `python -m backend.migrate`."


def run_async[T](main: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine on an event loop psycopg's async driver supports."""
    if sys.platform == "win32":
        return asyncio.run(main, loop_factory=asyncio.SelectorEventLoop)
    return asyncio.run(main)


def job_connector(dsn: str, *, max_size: int = 5) -> PsycopgConnector:
    """A procrastinate connector with its own pool."""
    return PsycopgConnector(conninfo=dsn, min_size=1, max_size=max_size)


async def missing_platform_schema(dsn: str) -> set[str]:
    """Return the job-queue and checkpoint schema objects that are missing."""
    async with await psycopg.AsyncConnection.connect(dsn) as db:
        rows = await (
            await db.execute(
                """SELECT table_name FROM information_schema.tables
                   WHERE table_schema = current_schema() AND table_name = ANY(%s)""",
                ([*CHECKPOINT_TABLES, "procrastinate_jobs"],),
            )
        ).fetchall()
        present = {row[0] for row in rows}
        missing = {
            table
            for table in (*CHECKPOINT_TABLES, "procrastinate_jobs")
            if table not in present
        }
        if "checkpoint_migrations" in present:
            version = await (
                await db.execute("SELECT max(v) FROM checkpoint_migrations")
            ).fetchone()
            expected = len(AsyncPostgresSaver.MIGRATIONS) - 1
            if version is None or version[0] is None or version[0] < expected:
                missing.add(f"checkpoint_migrations.v{expected}")
    return missing
