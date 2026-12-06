# Database schema and migrations

Both areas share one PostgreSQL database (with pgvector). It holds four kinds
of state, and one command creates or upgrades all of them:

```bash
uv run python -m backend.migrate      # needs DATABASE_URL
```

| State | Managed by | Applied by `backend.migrate` as |
| --- | --- | --- |
| Product tables: `studio_projects`, `studio_tasks`, `studio_loop_runs`, `studio_evidence`, `studio_artifacts`, `studio_run_events` | Alembic (`migrations/`) | `alembic upgrade head` |
| Evidence tables: `sources`, `loop_runs`, `claims`, `evidence`, `loop_iterations`, `decisions`, `run_events` | Alembic (`migrations/`) | `alembic upgrade head` |
| procrastinate job queue (`procrastinate_*` tables, types, functions), shared by both areas | Alembic revision `0001` | part of `alembic upgrade head` |
| LangGraph checkpoints (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) | `langgraph-checkpoint-postgres` | `PostgresSaver.setup()` (idempotent, versioned by LangGraph) |
| agentbarrier actions, approvals, and audit receipts (schema `AGENTBARRIER_SCHEMA`, default `agentbarrier`) | agentbarrier | `PostgresRuntimeStore(..., create_schema=True, migrate=True)` (idempotent, versioned by agentbarrier) |

Every step is safe to repeat. Compose runs the command in the `migrate` service
before the API and the worker start.

## Startup behavior

The API and the worker never create or alter schema. At startup each area
verifies that Alembic is at revision `0001`, that every table and column it
uses exists (including the queue and checkpoint tables and the checkpointer's
migration version), and that the agentbarrier schema is current. Otherwise the
process fails with a message that names what is missing and asks you to run
`python -m backend.migrate`.

## Commands

Run these from `examples/project_engineering_studio` with `DATABASE_URL` set:

```bash
uv run alembic upgrade head            # application and queue schema only
uv run alembic current
uv run alembic history --verbose
uv run alembic revision -m "add some_column to some_table"
uv run alembic downgrade -1
```

`migrations/env.py` takes the connection string from `-x db_url=...`, the
`database_url` attribute set by `backend.migrate`, the `sqlalchemy.url`
option, or `DATABASE_URL`, in that order, and uses the psycopg 3 driver.
Migrations hold a PostgreSQL advisory lock, so concurrent runs are serialized.

## Revisions

- `0001_baseline_schema.py`: the complete schema of both areas: every Product
  and Evidence table with its tenant ownership columns, tenant lookup indexes,
  ownership and status check constraints, the one-active-run-per-task index,
  per-user idempotency keys, and the procrastinate queue schema. Downgrading it
  drops the queue, then the Evidence and Product tables; the `vector`
  extension is left installed.

This chain starts fresh with the merged application: there is no upgrade path
from the databases of the two applications it replaces. Start from an empty
database (`docker compose down -v` with the Compose file of the old
application), or move data across with `pg_dump --data-only` after
`backend.migrate` has created the schema.

## procrastinate's schema

Revision `0001` installs the schema of the procrastinate version pinned in
`uv.lock` (`procrastinate.schema.SchemaManager.get_schema()`), so the queue is
versioned with the rest of the application schema. When you upgrade
procrastinate, add an Alembic revision that executes the new version's
migration scripts, in order, from the directory printed by
`uv run procrastinate schema --migrations-path`. Apply pre-migrations before
deploying the new workers and post-migrations after all workers run the new
version.

## PostgreSQL 18 data volume

Compose runs `pgvector/pgvector:pg18`. Its data directory is
`/var/lib/postgresql/18/docker`, so the `studio-postgres` volume is mounted at
`/var/lib/postgresql` (the image refuses to start with a volume at
`/var/lib/postgresql/data`).

## Tests

`tests/product/test_migrations.py` checks offline that the revision graph is
one baseline. With PostgreSQL (`TEST_DATABASE_URL` or a throwaway container) it
upgrades a fresh database to `head` and checks both areas' tables, the queue
schema, and the constraints; downgrades to `base` and checks that everything is
removed; round-trips the chain; and checks that runs waiting for
reconciliation count as active. `tests/evidence/test_migrations.py` upgrades
and downgrades inside a private schema, runs `setup_database` twice, and checks
that an unmigrated database is reported.
