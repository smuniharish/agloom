"""Evidence schema on the shared baseline, in a private PostgreSQL schema."""

from __future__ import annotations

from uuid import uuid4

import psycopg
import pytest
from agentbarrier.runtime import PostgresRuntimeStore
from alembic import command
from psycopg import sql
from psycopg.types.json import Jsonb

from backend.config import EvidenceSettings
from backend.db import SCHEMA_REVISION, missing_platform_schema
from backend.evidence.models import RunRequest, empty_accuracy
from backend.evidence.store import EvidenceStore
from backend.migrate import alembic_config, setup_database
from tests.evidence.support import SOURCES, TEST_PRINCIPAL

APP_TABLES = {
    "sources",
    "source_snapshots",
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


def _constraints(dsn: str, table: str) -> set[str]:
    with psycopg.connect(dsn) as db:
        rows = db.execute(
            """SELECT conname FROM pg_constraint
               WHERE conrelid = to_regclass(%s)""",
            (table,),
        ).fetchall()
    return {row[0] for row in rows}


@pytest.mark.postgres
async def test_snapshot_migration_preserves_legacy_published_evidence(
    schema_dsn: str,
) -> None:
    config = alembic_config(schema_dsn)
    command.upgrade(config, "0001")
    tenant = TEST_PRINCIPAL.tenant_id
    source = next(item for item in SOURCES if item.id == "VENDOR-SEC-001")
    run_id = uuid4()
    request = RunRequest(objective="Verify controls", topics=["encryption"])
    with psycopg.connect(schema_dsn) as db:
        db.execute(
            """INSERT INTO sources(id,title,uri,revision,body,embedding,tenant_id)
               VALUES(%s,%s,%s,%s,%s,%s::vector,%s)""",
            (
                source.id,
                source.title,
                source.uri,
                source.revision,
                source.body,
                "[" + ",".join(["0"] * 384) + "]",
                tenant,
            ),
        )
        db.execute(
            """INSERT INTO loop_runs(id,objective,topics,status,objective_state,
                accuracy,tenant_id,user_id,request,published_at)
               VALUES(%s,%s,%s,'approved','validated',%s,%s,%s,%s,now())""",
            (
                run_id,
                request.objective,
                Jsonb(request.topics),
                Jsonb(empty_accuracy(request.topics).model_dump()),
                tenant,
                TEST_PRINCIPAL.subject,
                Jsonb(request.model_dump(mode="json")),
            ),
        )
        db.execute(
            """INSERT INTO claims(run_id,claim_id,topic,text,status,tenant_id)
               VALUES(%s,'C1','encryption','Encrypted.','supported',%s)""",
            (run_id, tenant),
        )
        db.execute(
            """INSERT INTO evidence(run_id,claim_id,source_id,quote,valid,tenant_id)
               VALUES(%s,'C1',%s,'AES-256',true,%s)""",
            (run_id, source.id, tenant),
        )

    command.upgrade(config, "head")
    assert "source_snapshots" in _tables(schema_dsn)
    assert {"source_revision", "source_uri", "content_hash"} <= _columns(
        schema_dsn, "evidence"
    )
    assert "evidence_tenant_source_fkey" not in _constraints(schema_dsn, "evidence")
    store = EvidenceStore(schema_dsn)
    await store.open()
    try:
        legacy = await store.get_run(run_id)
    finally:
        await store.close()
    assert legacy is not None
    assert [item.model_dump() for item in legacy.evidence] == [
        {
            "claim_id": "C1",
            "source_id": source.id,
            "quote": "AES-256",
            "valid": True,
            "source_revision": None,
            "source_uri": None,
            "content_hash": None,
        }
    ]
    assert [item.body for item in legacy.sources] == [source.body]
    with psycopg.connect(schema_dsn) as db:
        db.execute("DELETE FROM sources WHERE id=%s", (source.id,))

    command.downgrade(config, "0001")
    assert "source_snapshots" not in _tables(schema_dsn)
    assert not {"source_revision", "source_uri", "content_hash"} & _columns(
        schema_dsn, "evidence"
    )
    assert "evidence_tenant_source_fkey" in _constraints(schema_dsn, "evidence")
    with psycopg.connect(schema_dsn) as db:
        kept = db.execute(
            "SELECT claim_id, source_id, quote FROM evidence WHERE run_id=%s",
            (run_id,),
        ).fetchall()
    assert kept == [("C1", source.id, "AES-256")]
