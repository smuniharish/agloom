"""Evidence schema on the shared baseline, in a private PostgreSQL schema."""

from __future__ import annotations

from uuid import uuid4

import psycopg
import pytest
from agentbarrier.runtime import PostgresRuntimeStore
from alembic import command
from psycopg import sql

from backend.config import EvidenceSettings
from backend.db import SCHEMA_REVISION, missing_platform_schema
from backend.evidence.store import EvidenceStore
from backend.migrate import alembic_config, setup_database

APP_TABLES = {
    "sources",
    "loop_runs",
    "claims",
    "evidence",
    "loop_iterations",
    "decisions",
    "run_events",
}


def _tables(dsn: str) -> set[str]:
    with psycopg.connect(dsn) as db:
        rows = db.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema()"
        ).fetchall()
    return {row[0] for row in rows}


def _columns(dsn: str, table: str) -> set[str]:
    with psycopg.connect(dsn) as db:
        rows = db.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s",
            (table,),
        ).fetchall()
    return {row[0] for row in rows}


@pytest.mark.postgres
async def test_upgrade_head_and_downgrade_base(schema_dsn: str) -> None:
    command.upgrade(alembic_config(schema_dsn), "head")
    tables = _tables(schema_dsn)
    assert tables >= APP_TABLES
    assert {
        "request",
        "idempotency_key",
        "job_id",
        "approval",
        "published_at",
        "updated_at",
    } <= _columns(schema_dsn, "loop_runs")
    assert "action_id" in _columns(schema_dsn, "decisions")
    assert await EvidenceStore(schema_dsn).verify_schema() == set()

    command.downgrade(alembic_config(schema_dsn), "base")
    assert not _tables(schema_dsn) & APP_TABLES


@pytest.mark.postgres
async def test_setup_database_prepares_every_schema(schema_dsn: str) -> None:
    barrier_schema = f"ab_{uuid4().hex[:12]}"
    settings = EvidenceSettings(database_url=schema_dsn, barrier_schema=barrier_schema)
    try:
        await setup_database(settings)
        await setup_database(settings)
        assert await EvidenceStore(schema_dsn).verify_schema() == set()
        assert await missing_platform_schema(schema_dsn) == set()
        PostgresRuntimeStore(schema_dsn, schema=barrier_schema).close()
    finally:
        with psycopg.connect(schema_dsn, autocommit=True) as db:
            db.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(barrier_schema)
                )
            )


@pytest.mark.postgres
async def test_unmigrated_database_is_reported(schema_dsn: str) -> None:
    missing = await EvidenceStore(schema_dsn).verify_schema()
    assert "loop_runs" in missing
    assert f"alembic_version.{SCHEMA_REVISION}" in missing
    assert "procrastinate_jobs" in await missing_platform_schema(schema_dsn)
