"""PostgreSQL persistence for compliance audits.

The stores share the application's psycopg connection pool and run their
queries in worker threads, which keeps them independent of the event loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .models import Audit, ComplianceRecord

TABLES = {
    "policies": "compliance_policies",
    "refresh_states": "compliance_refresh_state",
    "audits": "compliance_audits",
    "register": "compliance_register",
    "feedback": "compliance_feedback",
}


class AuditLog:
    """The application's record of every audit and its compliance record state."""

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def initialize(self) -> None:
        """Create the audit table."""
        with self._pool.connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS compliance_audits (
                    audit_id UUID PRIMARY KEY,
                    url TEXT NOT NULL,
                    payload JSONB NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """)

    async def save(self, audit: Audit) -> None:
        """Insert or replace an audit."""
        await asyncio.to_thread(self._save, audit)

    async def get(self, audit_id: UUID) -> Audit | None:
        """Return one audit."""
        return await asyncio.to_thread(self._get, audit_id)

    async def update_record(
        self, audit_id: UUID, record: ComplianceRecord
    ) -> Audit | None:
        """Replace the compliance record state of an audit in one statement.

        Only the record changes, so a concurrent update of another field is
        never overwritten with a stale copy of the audit.
        """
        return await asyncio.to_thread(self._update_record, audit_id, record)

    def _update_record(self, audit_id: UUID, record: ComplianceRecord) -> Audit | None:
        with self._pool.connection() as connection:
            row = connection.execute(
                """
                UPDATE compliance_audits
                SET payload = jsonb_set(payload, '{record}', %s), updated_at = now()
                WHERE audit_id = %s
                RETURNING payload
                """,
                (Jsonb(record.model_dump(mode="json")), audit_id),
            ).fetchone()
        return Audit.model_validate(row[0]) if row else None

    def _save(self, audit: Audit) -> None:
        with self._pool.connection() as connection:
            connection.execute(
                """
                INSERT INTO compliance_audits (audit_id, url, payload)
                VALUES (%s, %s, %s)
                ON CONFLICT (audit_id) DO UPDATE SET
                    payload = EXCLUDED.payload, updated_at = now()
                """,
                (audit.audit_id, audit.url, Jsonb(audit.model_dump(mode="json"))),
            )

    def _get(self, audit_id: UUID) -> Audit | None:
        with self._pool.connection() as connection:
            row = connection.execute(
                "SELECT payload FROM compliance_audits WHERE audit_id = %s",
                (audit_id,),
            ).fetchone()
        return Audit.model_validate(row[0]) if row else None


class ComplianceRegister:
    """The compliance register that site owners and auditors rely on.

    Publishing to it is the auditor's consequential side effect; the policy
    manager calls `ainvoke` at most once per audit.
    """

    description = "Publish a grounded audit verdict to the compliance register."

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def initialize(self) -> None:
        """Create the register table."""
        with self._pool.connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS compliance_register (
                    audit_id UUID PRIMARY KEY,
                    url TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    policy_ids JSONB NOT NULL,
                    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """)

    async def ainvoke(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Publish one audit and return its JSON-compatible receipt."""
        return await asyncio.to_thread(self._publish, dict(arguments))

    def _publish(self, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._pool.connection() as connection:
            connection.execute(
                """
                INSERT INTO compliance_register
                    (audit_id, url, verdict, summary, policy_ids)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (audit_id) DO NOTHING
                """,
                (
                    arguments["audit_id"],
                    arguments["url"],
                    arguments["verdict"],
                    arguments["summary"],
                    Jsonb(list(arguments["policy_ids"])),
                ),
            )
            row = connection.execute(
                """
                SELECT verdict, recorded_at FROM compliance_register
                WHERE audit_id = %s
                """,
                (arguments["audit_id"],),
            ).fetchone()
        if row is None:
            raise RuntimeError("the audit was not recorded")
        return {
            "audit_id": str(arguments["audit_id"]),
            "verdict": row[0],
            "recorded_at": row[1].isoformat(),
        }
