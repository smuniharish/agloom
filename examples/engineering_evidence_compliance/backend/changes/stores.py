"""PostgreSQL persistence for change investigations.

Each class implements the persistence contract of the package that uses it.
The stores share the application's psycopg connection pool; asynchronous
contracts run their queries in worker threads, which keeps them independent of
the event loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from typing import Any
from uuid import UUID

import psycopg
from agxai import (
    CanonicalEvent,
    Execution,
    ExecutionContext,
    ProvenanceLink,
    ProvenanceStore,
    RecordLookup,
    StoreFilter,
)
from agxai.core.contracts import StoreQuery
from agxai.core.models import XAIEvent
from behaviorweave import BehaviorState, BehaviorStateStore, StateStoreError
from mcp_capability_router import (
    Capability,
    CapabilityBatchRequest,
    CapabilityIdsRequest,
    CapabilityRegistry,
    CapabilityRequest,
    CapabilityType,
    Prompt,
    PromptArgument,
    RegistryListRequest,
    Resource,
    ResourceTemplate,
    ServerRequest,
    Tool,
)
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from ..stores import jsonable
from .models import Investigation, ReleaseDecision

TABLES = {
    "documents": "engineering_documents",
    "feedback": "engineering_feedback",
    "behavior_states": "engineering_behavior_state",
    "mcp_capabilities": "engineering_mcp_capabilities",
    "refresh_states": "engineering_refresh_state",
    "xai_records": "engineering_xai_records",
    "investigations": "engineering_investigations",
    "release_decisions": "engineering_release_register",
}


class PostgresBehaviorStateStore(BehaviorStateStore):
    """Durable BehaviorWeave pattern state with per-key serialized updates."""

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def initialize(self) -> None:
        """Create the behavior state table."""
        with self._pool.connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS engineering_behavior_state (
                    state_key TEXT PRIMARY KEY,
                    payload JSONB NOT NULL,
                    version BIGINT NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """)

    async def get(self, key: str) -> BehaviorState | None:
        """Return the state stored under `key`."""
        return await asyncio.to_thread(self._get, key)

    async def put(self, key: str, state: BehaviorState) -> None:
        """Store `state` under `key`."""
        if not isinstance(state, BehaviorState):
            raise StateStoreError("put requires a BehaviorState")
        await asyncio.to_thread(self._put, key, state)

    async def update(
        self, key: str, fn: Callable[[BehaviorState | None], BehaviorState]
    ) -> BehaviorState:
        """Replace the state under `key` with `fn(current)`, serialized per key."""
        return await asyncio.to_thread(self._update, key, fn)

    async def delete(self, key: str) -> None:
        """Remove the state stored under `key`."""
        await asyncio.to_thread(
            self._execute,
            "DELETE FROM engineering_behavior_state WHERE state_key = %s",
            (key,),
        )

    async def delete_scope(self, scope: str) -> int:
        """Remove every state of `scope` and return how many were removed."""
        return await asyncio.to_thread(
            self._execute,
            "DELETE FROM engineering_behavior_state WHERE payload->>'scope' = %s",
            (scope,),
        )

    async def close(self) -> None:
        """Keep the shared pool open; the application closes it."""

    def _get(self, key: str) -> BehaviorState | None:
        with self._pool.connection() as connection:
            row = connection.execute(
                "SELECT payload FROM engineering_behavior_state WHERE state_key = %s",
                (key,),
            ).fetchone()
        return BehaviorState.from_dict(row[0]) if row else None

    def _put(self, key: str, state: BehaviorState) -> None:
        with self._pool.connection() as connection:
            self._write(connection, key, state)

    def _update(
        self, key: str, fn: Callable[[BehaviorState | None], BehaviorState]
    ) -> BehaviorState:
        with self._pool.connection() as connection, connection.transaction():
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,)
            )
            row = connection.execute(
                "SELECT payload FROM engineering_behavior_state WHERE state_key = %s",
                (key,),
            ).fetchone()
            state = fn(BehaviorState.from_dict(row[0]) if row else None)
            if not isinstance(state, BehaviorState):
                raise StateStoreError("update function must return a BehaviorState")
            self._write(connection, key, state)
        return state

    def _execute(self, statement: str, values: tuple[Any, ...]) -> int:
        with self._pool.connection() as connection:
            return connection.execute(statement, values).rowcount

    @staticmethod
    def _write(
        connection: psycopg.Connection[Any], key: str, state: BehaviorState
    ) -> None:
        connection.execute(
            """
            INSERT INTO engineering_behavior_state (state_key, payload, version)
            VALUES (%s, %s, %s)
            ON CONFLICT (state_key) DO UPDATE SET
                payload = EXCLUDED.payload,
                version = EXCLUDED.version,
                updated_at = now()
            """,
            (key, Jsonb(state.to_dict()), state.version),
        )


_CAPABILITY_TYPES: dict[CapabilityType, type[Capability]] = {
    CapabilityType.TOOL: Tool,
    CapabilityType.RESOURCE: Resource,
    CapabilityType.RESOURCE_TEMPLATE: ResourceTemplate,
    CapabilityType.PROMPT: Prompt,
}


class PostgresCapabilityRegistry(CapabilityRegistry):
    """Durable MCP capability metadata for `mcp_capability_router.MCPRuntime`."""

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def initialize(self) -> None:
        """Create the capability table."""
        with self._pool.connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS engineering_mcp_capabilities (
                    capability_id TEXT PRIMARY KEY,
                    server_id TEXT NOT NULL,
                    capability_type TEXT NOT NULL,
                    payload JSONB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS engineering_mcp_capabilities_server
                    ON engineering_mcp_capabilities (server_id, capability_type);
                """)

    async def upsert_many(self, request: CapabilityBatchRequest) -> None:
        """Insert or replace capabilities by ID."""
        await asyncio.to_thread(self._upsert_many, request.capabilities)

    async def remove(self, request: CapabilityRequest) -> None:
        """Remove one capability."""
        await asyncio.to_thread(
            self._execute,
            "DELETE FROM engineering_mcp_capabilities WHERE capability_id = %s",
            (request.capability_id,),
        )

    async def remove_server(self, request: ServerRequest) -> None:
        """Remove every capability of one server."""
        await asyncio.to_thread(
            self._execute,
            "DELETE FROM engineering_mcp_capabilities WHERE server_id = %s",
            (request.server_id,),
        )

    async def get(self, request: CapabilityRequest) -> Capability | None:
        """Return one capability by ID."""
        rows = await asyncio.to_thread(
            self._select,
            "WHERE capability_id = %s",
            (request.capability_id,),
        )
        return rows[0] if rows else None

    async def get_many(self, request: CapabilityIdsRequest) -> dict[str, Capability]:
        """Return the requested capabilities that are stored, by ID."""
        rows = await asyncio.to_thread(
            self._select,
            "WHERE capability_id = ANY(%s)",
            (list(request.capability_ids),),
        )
        return {row.capability_id: row for row in rows}

    async def list(
        self, request: RegistryListRequest | None = None
    ) -> Sequence[Capability]:
        """Return the stored capabilities, optionally filtered."""
        request = request or RegistryListRequest()
        clauses: list[str] = []
        values: list[str] = []
        if request.server_id is not None:
            clauses.append("server_id = %s")
            values.append(request.server_id)
        if request.type is not None:
            clauses.append("capability_type = %s")
            values.append(CapabilityType(request.type).value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return await asyncio.to_thread(self._select, where, tuple(values))

    async def close(self) -> None:
        """Keep the shared pool open; the application closes it."""

    def _upsert_many(self, capabilities: Sequence[Capability]) -> None:
        with self._pool.connection() as connection, connection.transaction():
            for capability in capabilities:
                connection.execute(
                    """
                    INSERT INTO engineering_mcp_capabilities
                        (capability_id, server_id, capability_type, payload)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (capability_id) DO UPDATE SET
                        server_id = EXCLUDED.server_id,
                        capability_type = EXCLUDED.capability_type,
                        payload = EXCLUDED.payload
                    """,
                    (
                        capability.capability_id,
                        capability.server_id,
                        CapabilityType(capability.type).value,
                        Jsonb(jsonable(capability)),
                    ),
                )

    def _execute(self, statement: str, values: tuple[Any, ...]) -> None:
        with self._pool.connection() as connection:
            connection.execute(statement, values)

    def _select(self, where: str, values: tuple[Any, ...]) -> list[Capability]:
        with self._pool.connection() as connection:
            rows = connection.execute(
                f"""
                SELECT payload FROM engineering_mcp_capabilities {where}
                ORDER BY capability_id
                """,
                values,
            ).fetchall()
        return [_capability(row[0]) for row in rows]


def _capability(payload: Mapping[str, Any]) -> Capability:
    values = dict(payload)
    kind = CapabilityType(values.pop("type"))
    values["tags"] = frozenset(values.get("tags", ()))
    values["depends_on"] = frozenset(values.get("depends_on", ()))
    if kind is CapabilityType.PROMPT:
        values["arguments"] = tuple(
            PromptArgument(**argument) for argument in values.get("arguments", ())
        )
    return _CAPABILITY_TYPES[kind](**values)


def _event_types() -> dict[str, type[Any]]:
    found: dict[str, type[Any]] = {}
    pending: list[type[Any]] = [XAIEvent]
    while pending:
        current = pending.pop()
        found[current.__name__] = current
        pending.extend(current.__subclasses__())
    return found


_RECORD_TYPES: dict[str, type[Any]] = {
    "Execution": Execution,
    "ProvenanceLink": ProvenanceLink,
    **_event_types(),
}
type _Record = Execution | ProvenanceLink | CanonicalEvent


class PostgresProvenanceStore(ProvenanceStore):
    """Durable agxai executions, provenance links, and canonical events.

    Records are upserted by application, tenant, run, type, and ID (the latest
    write wins); queries are scoped to one application and tenant, and
    lookups, link traversals, and deletions to one run.
    """

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def initialize(self) -> None:
        """Create the provenance table, upgrading one keyed by type and ID only."""
        with self._pool.connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS engineering_xai_records (
                    record_type TEXT NOT NULL,
                    record_id TEXT NOT NULL,
                    application_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    recorded_at TIMESTAMPTZ NOT NULL,
                    sequence BIGINT NOT NULL,
                    source_id TEXT,
                    target_id TEXT,
                    payload JSONB NOT NULL
                );
                ALTER TABLE engineering_xai_records
                    DROP CONSTRAINT IF EXISTS engineering_xai_records_pkey;
                CREATE UNIQUE INDEX IF NOT EXISTS engineering_xai_records_key
                    ON engineering_xai_records
                    (application_id, tenant_id, run_id, record_type, record_id);
                CREATE INDEX IF NOT EXISTS engineering_xai_records_id
                    ON engineering_xai_records
                    (application_id, tenant_id, run_id, record_id);
                CREATE INDEX IF NOT EXISTS engineering_xai_records_target
                    ON engineering_xai_records
                    (application_id, tenant_id, run_id, target_id)
                    WHERE target_id IS NOT NULL;
                CREATE INDEX IF NOT EXISTS engineering_xai_records_source
                    ON engineering_xai_records
                    (application_id, tenant_id, run_id, source_id)
                    WHERE source_id IS NOT NULL;
                """)

    async def write(self, item: _Record) -> None:
        """Insert or replace one record."""
        await asyncio.to_thread(self._write, item)

    async def get(self, lookup: RecordLookup) -> _Record | None:
        """Return the record with the requested ID in the lookup's run.

        Raises:
            LookupError: If records of different types in the run share the ID.
        """
        rows = await asyncio.to_thread(
            self._rows,
            """
            SELECT record_type, payload FROM engineering_xai_records
            WHERE record_id = %s
              AND application_id = %s AND tenant_id = %s AND run_id = %s
            """,
            (lookup.entity_id, *_scope(lookup.context)),
        )
        if len(rows) > 1:
            raise LookupError("entity ID is ambiguous; use an isolation-aware query")
        return _load_record(rows[0]) if rows else None

    async def query(self, query: StoreQuery) -> AsyncIterator[_Record]:
        """Yield the records of one application and tenant in a stable order."""
        if not isinstance(query, StoreFilter):
            raise TypeError("PostgresProvenanceStore requires a StoreFilter")
        clauses = ["application_id = %s", "tenant_id = %s"]
        values: list[Any] = [query.application_id, query.tenant_id]
        if query.run_id is not None:
            clauses.append("run_id = %s")
            values.append(str(query.run_id))
        if query.item_type is not None:
            item_type = query.item_type
            clauses.append("record_type = ANY(%s)")
            values.append(
                [
                    name
                    for name, model in _RECORD_TYPES.items()
                    if issubclass(model, item_type)
                ]
            )
        values += [query.limit, query.offset]
        rows = await asyncio.to_thread(
            self._rows,
            f"""
            SELECT record_type, payload FROM engineering_xai_records
            WHERE {" AND ".join(clauses)}
            ORDER BY recorded_at, sequence, record_id
            LIMIT %s OFFSET %s
            """,
            tuple(values),
        )
        for row in rows:
            yield _load_record(row)

    async def parents(self, lookup: RecordLookup) -> Sequence[ProvenanceLink]:
        """Return links into the requested record within the lookup's run."""
        return await self._links("target_id", lookup)

    async def children(self, lookup: RecordLookup) -> Sequence[ProvenanceLink]:
        """Return links out of the requested record within the lookup's run."""
        return await self._links("source_id", lookup)

    async def delete_run(self, context: ExecutionContext) -> int:
        """Delete every record of the context's run and return how many."""
        return await asyncio.to_thread(self._delete_run, context)

    async def close(self) -> None:
        """Keep the shared pool open; the application closes it."""

    async def _links(
        self, column: str, lookup: RecordLookup
    ) -> tuple[ProvenanceLink, ...]:
        rows = await asyncio.to_thread(
            self._rows,
            f"""
            SELECT record_type, payload FROM engineering_xai_records
            WHERE record_type = 'ProvenanceLink' AND {column} = %s
              AND application_id = %s AND tenant_id = %s AND run_id = %s
            ORDER BY recorded_at, sequence, record_id
            """,
            (lookup.entity_id, *_scope(lookup.context)),
        )
        return tuple(ProvenanceLink.model_validate(row[1]) for row in rows)

    def _write(self, item: _Record) -> None:
        link = isinstance(item, ProvenanceLink)
        with self._pool.connection() as connection:
            connection.execute(
                """
                INSERT INTO engineering_xai_records (record_type, record_id,
                    application_id, tenant_id, run_id, recorded_at, sequence,
                    source_id, target_id, payload)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (application_id, tenant_id, run_id, record_type, record_id)
                DO UPDATE SET
                    recorded_at = EXCLUDED.recorded_at,
                    sequence = EXCLUDED.sequence,
                    source_id = EXCLUDED.source_id,
                    target_id = EXCLUDED.target_id,
                    payload = EXCLUDED.payload
                """,
                (
                    type(item).__name__,
                    str(item.id),
                    *_scope(item.context),
                    item.timestamp,
                    int(getattr(item, "sequence", -1)),
                    str(item.source_id) if link else None,
                    str(item.target_id) if link else None,
                    Jsonb(item.model_dump(mode="json")),
                ),
            )

    def _delete_run(self, context: ExecutionContext) -> int:
        with self._pool.connection() as connection:
            cursor = connection.execute(
                """
                DELETE FROM engineering_xai_records
                WHERE application_id = %s AND tenant_id = %s AND run_id = %s
                """,
                _scope(context),
            )
            return cursor.rowcount

    def _rows(self, statement: str, values: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        with self._pool.connection() as connection:
            return connection.execute(statement, values).fetchall()


def _scope(context: ExecutionContext) -> tuple[str, str, str]:
    return (context.application_id, context.tenant_id, str(context.run_id))


def _load_record(row: tuple[Any, ...]) -> _Record:
    return _RECORD_TYPES[row[0]].model_validate(row[1])


class InvestigationLog:
    """The application's record of every investigation and its decision state."""

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def initialize(self) -> None:
        """Create the investigation table."""
        with self._pool.connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS engineering_investigations (
                    investigation_id UUID PRIMARY KEY,
                    payload JSONB NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """)

    async def save(self, investigation: Investigation) -> None:
        """Insert or replace an investigation."""
        await asyncio.to_thread(self._save, investigation)

    async def get(self, investigation_id: UUID) -> Investigation | None:
        """Return one investigation."""
        return await asyncio.to_thread(self._get, investigation_id)

    async def update_decision(
        self, investigation_id: UUID, decision: ReleaseDecision
    ) -> Investigation | None:
        """Replace the release decision state of an investigation in one statement.

        Only the decision changes, so a concurrent update of another field is
        never overwritten with a stale copy of the investigation.
        """
        return await asyncio.to_thread(
            self._update_decision, investigation_id, decision
        )

    def _update_decision(
        self, investigation_id: UUID, decision: ReleaseDecision
    ) -> Investigation | None:
        with self._pool.connection() as connection:
            row = connection.execute(
                """
                UPDATE engineering_investigations
                SET payload = jsonb_set(payload, '{release_decision}', %s),
                    updated_at = now()
                WHERE investigation_id = %s
                RETURNING payload
                """,
                (Jsonb(decision.model_dump(mode="json")), investigation_id),
            ).fetchone()
        return Investigation.model_validate(row[0]) if row else None

    def _save(self, investigation: Investigation) -> None:
        with self._pool.connection() as connection:
            connection.execute(
                """
                INSERT INTO engineering_investigations (investigation_id, payload)
                VALUES (%s, %s)
                ON CONFLICT (investigation_id) DO UPDATE SET
                    payload = EXCLUDED.payload, updated_at = now()
                """,
                (
                    investigation.investigation_id,
                    Jsonb(investigation.model_dump(mode="json")),
                ),
            )

    def _get(self, investigation_id: UUID) -> Investigation | None:
        with self._pool.connection() as connection:
            row = connection.execute(
                """
                SELECT payload FROM engineering_investigations
                WHERE investigation_id = %s
                """,
                (investigation_id,),
            ).fetchone()
        return Investigation.model_validate(row[0]) if row else None


class ReleaseRegister:
    """The release register that deployment tooling reads.

    Publishing to it is the investigator's consequential side effect; the
    policy manager calls `ainvoke` at most once per investigation.
    """

    description = "Publish a validated go or no-go release decision."

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def initialize(self) -> None:
        """Create the register table."""
        with self._pool.connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS engineering_release_register (
                    investigation_id UUID PRIMARY KEY,
                    decision TEXT NOT NULL,
                    risk TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    citations JSONB NOT NULL,
                    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """)

    async def ainvoke(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Publish one decision and return its JSON-compatible receipt."""
        return await asyncio.to_thread(self._publish, dict(arguments))

    def _publish(self, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._pool.connection() as connection:
            connection.execute(
                """
                INSERT INTO engineering_release_register
                    (investigation_id, decision, risk, summary, citations)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (investigation_id) DO NOTHING
                """,
                (
                    arguments["investigation_id"],
                    arguments["decision"],
                    arguments["risk"],
                    arguments["summary"],
                    Jsonb(list(arguments["citations"])),
                ),
            )
            row = connection.execute(
                """
                SELECT decision, recorded_at FROM engineering_release_register
                WHERE investigation_id = %s
                """,
                (arguments["investigation_id"],),
            ).fetchone()
        if row is None:
            raise RuntimeError("the release decision was not recorded")
        return {
            "investigation_id": str(arguments["investigation_id"]),
            "decision": row[0],
            "recorded_at": row[1].isoformat(),
        }
