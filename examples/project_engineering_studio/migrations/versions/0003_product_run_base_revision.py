"""The base revision of every Product Studio run.

`studio_loop_runs.base_fingerprint` is the release fingerprint of the project's
active workspace the run's private copy was taken from (or was explicitly
rebased onto). A release is published only while the active workspace still
has that fingerprint, so a run can never overwrite a newer release with an
older snapshot. The column is nullable: runs created before this revision fall
back to the base recorded in their private workspace.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE studio_loop_runs ADD COLUMN base_fingerprint TEXT")
    op.execute(
        """ALTER TABLE studio_loop_runs ADD CONSTRAINT studio_runs_base_fingerprint_ck
           CHECK (base_fingerprint IS NULL OR base_fingerprint ~ '^[0-9a-f]{64}$')"""
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE studio_loop_runs "
        "DROP CONSTRAINT IF EXISTS studio_runs_base_fingerprint_ck"
    )
    op.execute("ALTER TABLE studio_loop_runs DROP COLUMN IF EXISTS base_fingerprint")
