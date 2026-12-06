"""PostgreSQL persistence both feature areas share.

The feedback and refresh classes implement the persistence contracts of
feedback-manager and refresh-engine; each area keeps its rows in its own
tables. All stores share one psycopg connection pool; asynchronous contracts
run their queries in worker threads, which keeps them independent of the event
loop.
"""

from __future__ import annotations

import asyncio
import dataclasses
import enum
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from datetime import datetime
from types import MappingProxyType
from typing import Any
from uuid import UUID

import psycopg
from feedback_manager import (
    FeedbackConflictError,
    FeedbackEvent,
    FeedbackNotFoundError,
    FeedbackQuery,
    FeedbackStoreError,
    validate_transition,
)
from feedback_manager.contracts.store import (
    FeedbackStore,
    GetFeedbackRequest,
    TransitionFeedbackRequest,
)
from pgvector.psycopg import register_vector
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from refresh_engine import (
    ResourceFingerprint,
    ResourceState,
    StateStore,
    StateTransaction,
)
from refresh_engine import StateStoreError as RefreshStoreError

from .settings import APPLICATION_ID


def open_pool(database_url: str, *, max_size: int = 10) -> ConnectionPool:
    """Open an autocommit connection pool with pgvector types registered."""
    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute("CREATE EXTENSION IF NOT EXISTS vector")
    pool = ConnectionPool(
        database_url,
        min_size=1,
        max_size=max_size,
        kwargs={"autocommit": True},
        configure=register_vector,
        open=False,
        name=APPLICATION_ID,
    )
    pool.open(wait=True, timeout=30)
    return pool


def table_counts(pool: ConnectionPool, tables: Mapping[str, str]) -> dict[str, int]:
    """Return the number of rows of every table in `tables`, by name."""
    counts: dict[str, int] = {}
    with pool.connection() as connection:
        for name, table in tables.items():
            row = connection.execute("SELECT to_regclass(%s)", (table,)).fetchone()
            exists = row is not None and row[0] is not None
            counted = (
                connection.execute(f"SELECT count(*) FROM {table}").fetchone()
                if exists
                else None
            )
            counts[name] = int(counted[0]) if counted else 0
    return counts


class PostgresFeedbackStore(FeedbackStore):
    """Durable `FeedbackManager` storage in one table.

    Idempotency keys are unique per tenant; events without an execution
    context tenant share the unscoped partition.
    """

    def __init__(self, pool: ConnectionPool, table: str) -> None:
        self._pool = pool
        self._table = table

    def initialize(self) -> None:
        """Create the feedback table, upgrading layouts of earlier versions.

        Tables created before tenancy gain `tenant_id`; tables that stored the
        unscoped partition as `''` under a `(tenant_id, idempotency_key)`
        constraint move it to `NULL` under the tenant-aware unique index.
        """
        table = self._table
        with self._pool.connection() as connection:
            connection.execute(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    feedback_id UUID PRIMARY KEY,
                    idempotency_key TEXT,
                    tenant_id TEXT,
                    target_type TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL,
                    payload JSONB NOT NULL
                );
                ALTER TABLE {table} ADD COLUMN IF NOT EXISTS tenant_id TEXT;
                ALTER TABLE {table}
                    DROP CONSTRAINT IF EXISTS {table}_idempotency_key_key,
                    DROP CONSTRAINT IF EXISTS {table}_tenant_id_idempotency_key_key,
                    ALTER COLUMN tenant_id DROP NOT NULL,
                    ALTER COLUMN tenant_id DROP DEFAULT;
                UPDATE {table} SET tenant_id = NULL WHERE tenant_id = '';
                CREATE UNIQUE INDEX IF NOT EXISTS {table}_idempotency
                    ON {table} (COALESCE(tenant_id, ''), idempotency_key)
                    WHERE idempotency_key IS NOT NULL;
                CREATE INDEX IF NOT EXISTS {table}_target
                    ON {table} (target_type, target_id, status);
                """)

    async def create(self, feedback: FeedbackEvent) -> FeedbackEvent:
        """Store an event, or return the one stored with its idempotency key."""
        return await asyncio.to_thread(self._create, feedback)

    async def get(self, request: GetFeedbackRequest) -> FeedbackEvent | None:
        """Return the event with `request.feedback_id`, if any."""
        return await asyncio.to_thread(self._get, request.feedback_id)

    async def transition(self, request: TransitionFeedbackRequest) -> FeedbackEvent:
        """Atomically move an event from `request.expected` to `request.status`."""
        return await asyncio.to_thread(self._transition, request)

    async def query(self, query: FeedbackQuery) -> Sequence[FeedbackEvent]:
        """Return the matching events in creation order."""
        return await asyncio.to_thread(self._query, query)

    def _create(self, feedback: FeedbackEvent) -> FeedbackEvent:
        key = feedback.idempotency_key
        tenant = _tenant(feedback)
        with self._pool.connection() as connection, connection.transaction():
            if key is not None and (existing := self._by_key(connection, tenant, key)):
                return existing
            try:
                inserted = connection.execute(
                    f"""
                    INSERT INTO {self._table} (feedback_id, idempotency_key,
                        tenant_id, target_type, target_id, status, created_at, payload)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (COALESCE(tenant_id, ''), idempotency_key)
                        WHERE idempotency_key IS NOT NULL
                    DO NOTHING
                    RETURNING feedback_id
                    """,
                    (
                        feedback.feedback_id,
                        key,
                        tenant,
                        str(feedback.target.type),
                        feedback.target.id,
                        feedback.status.value,
                        feedback.created_at,
                        Jsonb(feedback.model_dump(mode="json")),
                    ),
                ).fetchone()
            except psycopg.errors.UniqueViolation as error:
                raise FeedbackStoreError(
                    "a feedback event with this ID already exists",
                    feedback_id=feedback.feedback_id,
                ) from error
        if inserted is None and key is not None:
            with self._pool.connection() as connection:
                existing = self._by_key(connection, tenant, key)
            if existing is not None:
                return existing
        return feedback

    def _by_key(
        self, connection: psycopg.Connection[Any], tenant: str | None, key: str
    ) -> FeedbackEvent | None:
        row = connection.execute(
            f"""
            SELECT payload FROM {self._table}
            WHERE COALESCE(tenant_id, '') = %s AND idempotency_key = %s
            """,
            (tenant or "", key),
        ).fetchone()
        return FeedbackEvent.model_validate(row[0]) if row else None

    def _get(self, feedback_id: UUID) -> FeedbackEvent | None:
        with self._pool.connection() as connection:
            row = connection.execute(
                f"SELECT payload FROM {self._table} WHERE feedback_id = %s",
                (feedback_id,),
            ).fetchone()
        return FeedbackEvent.model_validate(row[0]) if row else None

    def _transition(self, request: TransitionFeedbackRequest) -> FeedbackEvent:
        feedback_id, status, expected = (
            request.feedback_id,
            request.status,
            request.expected,
        )
        with self._pool.connection() as connection, connection.transaction():
            row = connection.execute(
                f"SELECT payload FROM {self._table} WHERE feedback_id = %s FOR UPDATE",
                (feedback_id,),
            ).fetchone()
            if row is None:
                raise FeedbackNotFoundError(
                    "unknown feedback event", feedback_id=feedback_id
                )
            current = FeedbackEvent.model_validate(row[0])
            if current.status != expected:
                raise FeedbackConflictError(
                    f"feedback is {current.status}, not the expected {expected}",
                    feedback_id=feedback_id,
                    current_status=current.status.value,
                    requested_status=status.value,
                )
            if validate_transition(feedback_id, expected, status).idempotent:
                return current
            updated = current.with_status(status, resolution=request.resolution)
            connection.execute(
                f"""
                UPDATE {self._table} SET status = %s, payload = %s
                WHERE feedback_id = %s
                """,
                (
                    updated.status.value,
                    Jsonb(updated.model_dump(mode="json")),
                    feedback_id,
                ),
            )
        return updated

    def _query(self, query: FeedbackQuery) -> list[FeedbackEvent]:
        clauses: list[str] = []
        values: list[Any] = []
        for column, value in (
            ("idempotency_key", query.idempotency_key),
            ("tenant_id", query.tenant_id),
            ("target_type", query.target_type),
            ("target_id", query.target_id),
            ("status", query.status.value if query.status is not None else None),
        ):
            if value is not None:
                clauses.append(f"{column} = %s")
                values.append(str(value))
        if query.unscoped_only:
            clauses.append("tenant_id IS NULL")
        if query.created_after is not None:
            clauses.append("created_at >= %s")
            values.append(query.created_after)
        if query.created_before is not None:
            clauses.append("created_at < %s")
            values.append(query.created_before)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "DESC" if query.newest_first else "ASC"
        with self._pool.connection() as connection:
            rows = connection.execute(
                f"""
                SELECT payload FROM {self._table} {where}
                ORDER BY created_at {order}, feedback_id {order}
                """,
                values,
            ).fetchall()
        matches: list[FeedbackEvent] = []
        for row in rows:
            event = FeedbackEvent.model_validate(row[0])
            if query.matches(event):
                matches.append(event)
                if len(matches) == query.limit:
                    break
        return matches


def _tenant(feedback: FeedbackEvent) -> str | None:
    context = feedback.execution_context
    return None if context is None else context.tenant_id


class PostgresRefreshStore(StateStore):
    """Durable `RefreshEngine` fingerprints, so restarts refresh only changes."""

    def __init__(self, pool: ConnectionPool, table: str) -> None:
        self._pool = pool
        self._table = table

    def initialize(self) -> None:
        """Create the refresh state table."""
        with self._pool.connection() as connection:
            connection.execute(f"""
                CREATE TABLE IF NOT EXISTS {self._table} (
                    resource_id TEXT PRIMARY KEY,
                    payload JSONB NOT NULL
                )
                """)

    async def load_all(self) -> Mapping[str, ResourceState]:
        """Return the last committed state of every resource."""
        return await asyncio.to_thread(self._load_all)

    async def transaction(self) -> PostgresRefreshTransaction:
        """Create a transaction that applies its changes atomically."""
        return PostgresRefreshTransaction(self._pool, self._table)

    def _load_all(self) -> Mapping[str, ResourceState]:
        with self._pool.connection() as connection:
            rows = connection.execute(
                f"SELECT resource_id, payload FROM {self._table}"
            ).fetchall()
        return MappingProxyType({row[0]: _resource_state(row[1]) for row in rows})


class PostgresRefreshTransaction(StateTransaction):
    """Applies staged refresh state changes in one database transaction."""

    def __init__(self, pool: ConnectionPool, table: str) -> None:
        super().__init__()
        self._pool = pool
        self._table = table

    async def apply_changes(
        self,
        puts: Mapping[str, ResourceState],
        deletes: AbstractSet[str],
        /,
    ) -> None:
        """Persist the staged upserts and deletions atomically."""
        try:
            await asyncio.to_thread(self._apply, dict(puts), set(deletes))
        except psycopg.Error as error:
            raise RefreshStoreError(f"refresh state was not saved: {error}") from error

    def _apply(self, puts: dict[str, ResourceState], deletes: set[str]) -> None:
        with self._pool.connection() as connection, connection.transaction():
            for resource_id in deletes:
                connection.execute(
                    f"DELETE FROM {self._table} WHERE resource_id = %s",
                    (resource_id,),
                )
            for resource_id, state in puts.items():
                connection.execute(
                    f"""
                    INSERT INTO {self._table} (resource_id, payload)
                    VALUES (%s, %s)
                    ON CONFLICT (resource_id) DO UPDATE SET payload = EXCLUDED.payload
                    """,
                    (resource_id, Jsonb(jsonable(state))),
                )


def _resource_state(payload: Mapping[str, Any]) -> ResourceState:
    return ResourceState(
        payload["resource_id"],
        ResourceFingerprint(**payload["fingerprint"]),
        version=payload.get("version"),
        cheap_indicator=payload.get("cheap_indicator"),
        snapshot_metadata=payload.get("snapshot_metadata") or {},
        dependencies=frozenset(payload.get("dependencies") or ()),
        refreshed_at=datetime.fromisoformat(payload["refreshed_at"]),
    )


def jsonable(value: Any) -> Any:
    """Convert dataclasses, enums, datetimes, and collections to JSON values."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: jsonable(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, AbstractSet):
        return sorted(jsonable(item) for item in value)
    if isinstance(value, list | tuple):
        return [jsonable(item) for item in value]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)
