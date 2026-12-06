"""Baseline schema of the Project Engineering Studio.

Creates, in one revision:

- the `vector` extension used by the embeddings of both areas;
- the Product area tables (`studio_*`): projects, tasks, bounded loop runs,
  per-criterion evidence, released artifacts, and the ordered run event log;
- the Evidence area tables: sources, loop runs, claims, evidence, loop
  iterations, reviewer decisions, and the ordered run event log;
- procrastinate's job queue schema (version pinned in `uv.lock`), shared by
  both areas' jobs.

Every tenant-owned row carries `tenant_id`; child rows reference their parent
through composite `(tenant_id, id)` foreign keys, so a row can never point at
another tenant's data.

Revision ID: 0001
Revises:
"""

from __future__ import annotations

from alembic import op
from procrastinate.schema import SchemaManager

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_RUN_STATUSES = (
    "'queued','running','awaiting_approval','awaiting_reconciliation',"
    "'completed','failed','cancelled','rejected'"
)
_ACTIVE_RUN_STATUSES = (
    "'queued','running','awaiting_approval','awaiting_reconciliation'"
)

_PRODUCT = (
    """CREATE TABLE studio_projects (
        id UUID PRIMARY KEY,
        name TEXT NOT NULL,
        objective TEXT NOT NULL,
        acceptance_criteria JSONB NOT NULL,
        embedding vector(384) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        UNIQUE (tenant_id, id)
    )""",
    f"""CREATE TABLE studio_tasks (
        id UUID PRIMARY KEY,
        project_id UUID NOT NULL,
        title TEXT NOT NULL,
        objective TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        UNIQUE (tenant_id, id),
        CONSTRAINT studio_tasks_tenant_project_fkey FOREIGN KEY (tenant_id, project_id)
            REFERENCES studio_projects (tenant_id, id),
        CONSTRAINT studio_tasks_status_ck CHECK (status IN ({_RUN_STATUSES}))
    )""",
    f"""CREATE TABLE studio_loop_runs (
        id UUID PRIMARY KEY,
        task_id UUID NOT NULL,
        status TEXT NOT NULL,
        proof JSONB NOT NULL,
        result JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        finished_at TIMESTAMPTZ,
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        approvals JSONB NOT NULL DEFAULT '[]'::jsonb,
        job_id BIGINT,
        idempotency_key TEXT,
        UNIQUE (tenant_id, id),
        CONSTRAINT studio_runs_tenant_task_fkey FOREIGN KEY (tenant_id, task_id)
            REFERENCES studio_tasks (tenant_id, id),
        CONSTRAINT studio_runs_status_ck CHECK (status IN ({_RUN_STATUSES}))
    )""",
    """CREATE TABLE studio_evidence (
        id UUID PRIMARY KEY,
        run_id UUID NOT NULL,
        iteration INTEGER NOT NULL,
        criterion_id TEXT NOT NULL,
        source TEXT NOT NULL,
        passed BOOLEAN NOT NULL,
        summary TEXT NOT NULL,
        details JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        tenant_id TEXT NOT NULL,
        CONSTRAINT studio_evidence_tenant_run_fkey FOREIGN KEY (tenant_id, run_id)
            REFERENCES studio_loop_runs (tenant_id, id)
    )""",
    """CREATE TABLE studio_artifacts (
        id UUID PRIMARY KEY,
        project_id UUID NOT NULL,
        path TEXT NOT NULL,
        kind TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        metadata JSONB NOT NULL,
        embedding vector(384) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        tenant_id TEXT NOT NULL,
        CONSTRAINT studio_artifacts_tenant_project_fkey
            FOREIGN KEY (tenant_id, project_id)
            REFERENCES studio_projects (tenant_id, id)
    )""",
    """CREATE TABLE studio_run_events (
        sequence BIGSERIAL PRIMARY KEY,
        run_id UUID NOT NULL,
        ownership JSONB NOT NULL DEFAULT '{}'::jsonb,
        event_type TEXT NOT NULL,
        payload JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT studio_events_identity_ck CHECK (
            jsonb_typeof(ownership -> 'tenant_id') = 'string'
            AND length(ownership ->> 'tenant_id') > 0
            AND jsonb_typeof(ownership -> 'user_id') = 'string'
            AND length(ownership ->> 'user_id') > 0
        )
    )""",
    "CREATE INDEX studio_projects_tenant_idx ON studio_projects (tenant_id)",
    """CREATE INDEX studio_projects_tenant_created_idx
        ON studio_projects (tenant_id, created_at)""",
    """CREATE INDEX studio_tasks_tenant_project_idx
        ON studio_tasks (tenant_id, project_id)""",
    "CREATE INDEX studio_loop_runs_tenant_idx ON studio_loop_runs (tenant_id)",
    "CREATE INDEX studio_runs_tenant_task_idx ON studio_loop_runs (tenant_id, task_id)",
    f"""CREATE UNIQUE INDEX studio_one_active_run_per_task_idx
        ON studio_loop_runs (tenant_id, task_id)
        WHERE status IN ({_ACTIVE_RUN_STATUSES})""",
    """CREATE UNIQUE INDEX studio_runs_idempotency_idx
        ON studio_loop_runs (tenant_id, user_id, task_id, idempotency_key)
        WHERE idempotency_key IS NOT NULL""",
    """CREATE INDEX studio_evidence_tenant_run_idx
        ON studio_evidence (tenant_id, run_id)""",
    """CREATE UNIQUE INDEX studio_evidence_iteration_criterion_idx
        ON studio_evidence (tenant_id, run_id, iteration, criterion_id)""",
    """CREATE INDEX studio_artifacts_tenant_project_idx
        ON studio_artifacts (tenant_id, project_id)""",
    """CREATE INDEX studio_artifact_embedding_idx
        ON studio_artifacts USING hnsw (embedding vector_cosine_ops)""",
    """CREATE INDEX studio_run_events_run_sequence_idx
        ON studio_run_events (run_id, ownership, sequence)""",
)

_EVIDENCE = (
    """CREATE TABLE sources (
        id TEXT NOT NULL,
        title TEXT NOT NULL,
        uri TEXT NOT NULL,
        revision TEXT NOT NULL,
        body TEXT NOT NULL,
        retrieved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        embedding vector(384) NOT NULL,
        tenant_id TEXT NOT NULL,
        PRIMARY KEY (tenant_id, id)
    )""",
    """CREATE TABLE loop_runs (
        id UUID PRIMARY KEY,
        objective TEXT NOT NULL,
        topics JSONB NOT NULL,
        status TEXT NOT NULL,
        objective_state TEXT NOT NULL,
        termination TEXT,
        accuracy JSONB NOT NULL,
        synthesis JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        execution_status TEXT NOT NULL DEFAULT 'queued',
        error TEXT,
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        request JSONB NOT NULL,
        idempotency_key TEXT,
        job_id BIGINT,
        approval JSONB,
        published_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, id)
    )""",
    """CREATE TABLE claims (
        run_id UUID NOT NULL,
        claim_id TEXT NOT NULL,
        topic TEXT,
        text TEXT NOT NULL,
        status TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        PRIMARY KEY (run_id, claim_id),
        CONSTRAINT claims_tenant_run_fkey FOREIGN KEY (tenant_id, run_id)
            REFERENCES loop_runs (tenant_id, id)
    )""",
    """CREATE TABLE evidence (
        run_id UUID,
        claim_id TEXT,
        source_id TEXT,
        quote TEXT NOT NULL,
        valid BOOLEAN NOT NULL,
        tenant_id TEXT NOT NULL,
        CONSTRAINT evidence_tenant_run_fkey FOREIGN KEY (tenant_id, run_id)
            REFERENCES loop_runs (tenant_id, id),
        CONSTRAINT evidence_tenant_source_fkey FOREIGN KEY (tenant_id, source_id)
            REFERENCES sources (tenant_id, id)
    )""",
    """CREATE TABLE loop_iterations (
        run_id UUID NOT NULL,
        iteration INTEGER NOT NULL,
        observation JSONB NOT NULL,
        decision JSONB NOT NULL,
        tenant_id TEXT NOT NULL,
        PRIMARY KEY (run_id, iteration),
        CONSTRAINT iterations_tenant_run_fkey FOREIGN KEY (tenant_id, run_id)
            REFERENCES loop_runs (tenant_id, id)
    )""",
    """CREATE TABLE decisions (
        id UUID PRIMARY KEY,
        run_id UUID,
        decision TEXT NOT NULL,
        note TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        action_id TEXT,
        CONSTRAINT decisions_tenant_run_fkey FOREIGN KEY (tenant_id, run_id)
            REFERENCES loop_runs (tenant_id, id)
    )""",
    """CREATE TABLE run_events (
        sequence BIGSERIAL PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        run_id UUID NOT NULL,
        event_type TEXT NOT NULL,
        payload JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT run_events_tenant_run_fkey FOREIGN KEY (tenant_id, run_id)
            REFERENCES loop_runs (tenant_id, id) ON DELETE CASCADE
    )""",
    "CREATE INDEX sources_tenant_idx ON sources (tenant_id)",
    "CREATE INDEX loop_runs_tenant_idx ON loop_runs (tenant_id)",
    "CREATE INDEX loop_runs_tenant_created_idx ON loop_runs (tenant_id, created_at)",
    """CREATE UNIQUE INDEX loop_runs_idempotency_idx
        ON loop_runs (tenant_id, user_id, idempotency_key)
        WHERE idempotency_key IS NOT NULL""",
    "CREATE INDEX claims_tenant_run_idx ON claims (tenant_id, run_id)",
    "CREATE INDEX evidence_tenant_run_idx ON evidence (tenant_id, run_id)",
    "CREATE INDEX iterations_tenant_run_idx ON loop_iterations (tenant_id, run_id)",
    "CREATE INDEX decisions_tenant_run_idx ON decisions (tenant_id, run_id)",
    """CREATE INDEX run_events_tenant_run_sequence_idx
        ON run_events (tenant_id, run_id, sequence)""",
)

_DROP_PROCRASTINATE_FUNCTIONS = """DO $$
    DECLARE item record;
    BEGIN
      FOR item IN
        SELECT p.oid::regprocedure AS signature
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = current_schema()
          AND starts_with(p.proname, 'procrastinate')
      LOOP
        EXECUTE 'DROP FUNCTION IF EXISTS ' || item.signature || ' CASCADE';
      END LOOP;
    END $$"""

_DROP_PROCRASTINATE_TYPES = """DO $$
    DECLARE item record;
    BEGIN
      FOR item IN
        SELECT t.oid::regtype AS name
        FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE n.nspname = current_schema() AND t.typtype IN ('c', 'e')
          AND starts_with(t.typname, 'procrastinate')
      LOOP
        EXECUTE 'DROP TYPE IF EXISTS ' || item.name || ' CASCADE';
      END LOOP;
    END $$"""


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    for statement in (*_PRODUCT, *_EVIDENCE):
        op.execute(statement)
    # The schema contains literal `%` characters; psycopg sends a statement
    # verbatim only when it is executed without parameters.
    op.get_bind().connection.driver_connection.execute(SchemaManager.get_schema())


def downgrade() -> None:
    op.execute(_DROP_PROCRASTINATE_FUNCTIONS)
    op.execute("""DROP TABLE IF EXISTS procrastinate_events,
        procrastinate_periodic_defers, procrastinate_jobs, procrastinate_workers
        CASCADE""")
    op.execute(_DROP_PROCRASTINATE_TYPES)
    op.execute("""DROP TABLE run_events, decisions, loop_iterations, evidence,
        claims, loop_runs, sources""")
    op.execute("""DROP TABLE studio_run_events, studio_artifacts, studio_evidence,
        studio_loop_runs, studio_tasks, studio_projects""")
