"""Alembic migrations, including procrastinate's job queue schema."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from psycopg import sql

from backend.config import APP_ROOT
from backend.db import SCHEMA_REVISION
from backend.migrate import alembic_config
from tests.product.conftest import with_database

STUDIO_TABLES = {
    "studio_projects",
    "studio_tasks",
    "studio_loop_runs",
    "studio_evidence",
    "studio_artifacts",
    "studio_run_events",
}
EVIDENCE_TABLES = {
    "sources",
    "loop_runs",
    "claims",
    "evidence",
    "loop_iterations",
    "decisions",
    "run_events",
}
QUEUE_TABLES = {
    "procrastinate_jobs",
    "procrastinate_events",
    "procrastinate_periodic_defers",
    "procrastinate_workers",
}


def test_migration_graph_is_one_chain_from_the_baseline() -> None:
    config = Config(str(APP_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(APP_ROOT / "migrations"))
    script = ScriptDirectory.from_config(config)

    assert script.get_heads() == [SCHEMA_REVISION]
    revisions = list(script.walk_revisions())
    assert revisions[0].revision == SCHEMA_REVISION
    for newer, older in pairwise(revisions):
        assert newer.down_revision == older.revision
    assert revisions[-1].revision == "0001"
    assert revisions[-1].down_revision is None


@pytest.fixture
def empty_database(postgres_url: str) -> Iterator[str]:
    name = f"studio_migration_{uuid4().hex[:10]}"
    with psycopg.connect(postgres_url, autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield with_database(postgres_url, name)
    finally:
        with psycopg.connect(postgres_url, autocommit=True) as db:
            db.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(name)
                )
            )


def _tables(url: str) -> set[str]:
    with psycopg.connect(url) as db:
        return {
            row[0]
            for row in db.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            ).fetchall()
        }


def _columns(url: str, table: str) -> set[str]:
    with psycopg.connect(url) as db:
        return {
            row[0]
            for row in db.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s",
                (table,),
            ).fetchall()
        }


@pytest.mark.postgres
def test_upgrade_head_installs_the_application_and_queue_schema(
    empty_database: str,
) -> None:
    config = alembic_config(empty_database)
    command.upgrade(config, "head")
    tables = _tables(empty_database)

    assert tables >= STUDIO_TABLES | EVIDENCE_TABLES | QUEUE_TABLES
    with psycopg.connect(empty_database) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            SCHEMA_REVISION,
        )
    assert {
        "approvals",
        "base_fingerprint",
        "job_id",
        "idempotency_key",
        "tenant_id",
        "user_id",
    } <= _columns(empty_database, "studio_loop_runs")
    with psycopg.connect(empty_database) as db:
        functions = db.execute(
            "SELECT count(*) FROM pg_proc WHERE starts_with(proname, 'procrastinate')"
        ).fetchone()[0]
        db.execute(
            """INSERT INTO studio_projects (id,name,objective,acceptance_criteria,embedding,tenant_id,user_id)
               VALUES (gen_random_uuid(),'p','objective','[]',array_fill(0,ARRAY[384])::vector,'t','u')"""
        )
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                """INSERT INTO studio_tasks (id,project_id,title,objective,status,tenant_id,user_id)
                   SELECT gen_random_uuid(), id, 't', 'objective', 'paused', 't', 'u' FROM studio_projects"""
            )
    assert functions > 0

    command.downgrade(config, "base")
    remaining = _tables(empty_database)
    assert not remaining & (STUDIO_TABLES | EVIDENCE_TABLES | QUEUE_TABLES)
    with psycopg.connect(empty_database) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM pg_proc WHERE starts_with(proname, 'procrastinate')"
            ).fetchone()[0]
            == 0
        )


@pytest.mark.postgres
def test_downgrade_and_upgrade_round_trip(empty_database: str) -> None:
    config = alembic_config(empty_database)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    assert not _tables(empty_database) & (
        STUDIO_TABLES | EVIDENCE_TABLES | QUEUE_TABLES
    )
    command.upgrade(config, "head")
    assert _tables(empty_database) >= STUDIO_TABLES | EVIDENCE_TABLES | QUEUE_TABLES


@pytest.mark.postgres
def test_runs_can_wait_for_reconciliation_and_count_as_active(
    empty_database: str,
) -> None:
    config = alembic_config(empty_database)
    command.upgrade(config, "head")
    with psycopg.connect(empty_database) as db:
        project = db.execute(
            """INSERT INTO studio_projects (id,name,objective,acceptance_criteria,embedding,tenant_id,user_id)
               VALUES (gen_random_uuid(),'p','objective','[]',array_fill(0,ARRAY[384])::vector,'t','u')
               RETURNING id"""
        ).fetchone()[0]
        task = db.execute(
            """INSERT INTO studio_tasks (id,project_id,title,objective,status,tenant_id,user_id)
               VALUES (gen_random_uuid(), %s, 't', 'objective', 'awaiting_reconciliation', 't', 'u')
               RETURNING id""",
            (project,),
        ).fetchone()[0]
        insert_run = """INSERT INTO studio_loop_runs (id,task_id,status,proof,result,tenant_id,user_id)
            VALUES (gen_random_uuid(), %s, %s, '{}', '{}', 't', 'u')"""
        db.execute(insert_run, (task, "awaiting_reconciliation"))
        db.commit()
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            db.execute(insert_run, (task, "queued"))
