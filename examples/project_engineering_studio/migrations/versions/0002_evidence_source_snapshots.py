"""Immutable, content-addressed snapshots of the sources published evidence cites.

- `source_snapshots` keeps the exact cited source content of every published
  citation, keyed by `(tenant_id, content_hash)` (SHA-256 of the source's
  identity and content), so identical content is stored once per tenant. A
  trigger rejects every update, delete, and truncate: snapshots are
  insert-only.
- `evidence` rows record the cited source revision, URI, and snapshot hash.
  The columns are nullable: evidence published before this revision has no
  snapshot and keeps rendering from the live sources.
- The `evidence -> sources` foreign key is replaced by `evidence ->
  source_snapshots`, so deleting or re-indexing a source never touches
  published evidence.

The downgrade restores the previous schema; it re-creates the `evidence ->
sources` foreign key as `NOT VALID` so evidence that cites since-deleted
sources is kept.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_UPGRADE = (
    """CREATE TABLE source_snapshots (
        tenant_id TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        source_id TEXT NOT NULL,
        revision TEXT NOT NULL,
        title TEXT NOT NULL,
        uri TEXT NOT NULL,
        body TEXT NOT NULL,
        retrieved_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id, content_hash),
        CONSTRAINT source_snapshots_hash_ck CHECK (content_hash ~ '^[0-9a-f]{64}$')
    )""",
    """CREATE INDEX source_snapshots_tenant_source_idx
        ON source_snapshots (tenant_id, source_id, revision)""",
    """CREATE FUNCTION source_snapshots_immutable() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'source snapshots are immutable'
            USING ERRCODE = 'restrict_violation';
        END $$""",
    """CREATE TRIGGER source_snapshots_immutable_rows
        BEFORE UPDATE OR DELETE ON source_snapshots
        FOR EACH ROW EXECUTE FUNCTION source_snapshots_immutable()""",
    """CREATE TRIGGER source_snapshots_immutable_truncate
        BEFORE TRUNCATE ON source_snapshots
        FOR EACH STATEMENT EXECUTE FUNCTION source_snapshots_immutable()""",
    "ALTER TABLE evidence DROP CONSTRAINT evidence_tenant_source_fkey",
    """ALTER TABLE evidence
        ADD COLUMN source_revision TEXT,
        ADD COLUMN source_uri TEXT,
        ADD COLUMN content_hash TEXT,
        ADD CONSTRAINT evidence_tenant_snapshot_fkey
            FOREIGN KEY (tenant_id, content_hash)
            REFERENCES source_snapshots (tenant_id, content_hash),
        ADD CONSTRAINT evidence_snapshot_identity_ck CHECK (
            content_hash IS NULL
            OR (source_revision IS NOT NULL AND source_uri IS NOT NULL)
        )""",
    """CREATE INDEX evidence_tenant_snapshot_idx
        ON evidence (tenant_id, content_hash)""",
)

_DOWNGRADE = (
    "DROP INDEX evidence_tenant_snapshot_idx",
    """ALTER TABLE evidence
        DROP CONSTRAINT evidence_snapshot_identity_ck,
        DROP CONSTRAINT evidence_tenant_snapshot_fkey,
        DROP COLUMN content_hash,
        DROP COLUMN source_uri,
        DROP COLUMN source_revision""",
    """ALTER TABLE evidence ADD CONSTRAINT evidence_tenant_source_fkey
        FOREIGN KEY (tenant_id, source_id) REFERENCES sources (tenant_id, id)
        NOT VALID""",
    "DROP TABLE source_snapshots",
    "DROP FUNCTION source_snapshots_immutable()",
)


def upgrade() -> None:
    for statement in _UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    for statement in _DOWNGRADE:
        op.execute(statement)
