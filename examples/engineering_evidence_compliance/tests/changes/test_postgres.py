"""PostgreSQL implementations of the change investigations persistence.

These tests need a disposable PostgreSQL database with pgvector; they drop and
recreate the application tables. Set `EVIDENCE_TEST_DATABASE_URL`, for
example to a `pgvector/pgvector:pg18` container.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import AsyncIterator
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
)
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from agentbarrier import Decision
from agentbarrier.errors import ApprovalRequired
from agentbarrier.runtime import PostgresRuntimeStore
from agxai import (
    Execution,
    ProvenanceLink,
    RecordLookup,
    StoreFilter,
    XAIConfig,
    XAIRuntime,
)
from agxai import ProvenanceStore as ProvenanceStoreContract
from agxai.testing import ProvenanceStoreContract as ProvenanceStoreConformance
from backend.app import create_app
from backend.changes.evidence import EvidenceIndex, IndexOperation, WorkspaceSource
from backend.changes.governance import RELEASE_DECISION, policy_manager, runtime_policy
from backend.changes.models import Investigation, ReleaseDecision
from backend.changes.runtime import Runtime as ChangesRuntime
from backend.changes.runtime import open_runtime, postgres_backends
from backend.changes.stores import (
    TABLES,
    InvestigationLog,
    PostgresBehaviorStateStore,
    PostgresCapabilityRegistry,
    PostgresProvenanceStore,
    ReleaseRegister,
)
from backend.observability import AppTelemetry
from backend.runtime import Runtime
from backend.settings import Settings
from backend.stores import PostgresFeedbackStore, PostgresRefreshStore, table_counts
from behaviorweave import BehaviorState
from behaviorweave.testing import BehaviorStateStoreContract
from fastapi.testclient import TestClient
from feedback_manager import (
    FeedbackCategory,
    FeedbackConflictError,
    FeedbackIdRequest,
    FeedbackManager,
    FeedbackManagerConfig,
    FeedbackQuery,
    FeedbackSource,
    FeedbackStatus,
    FeedbackTarget,
    FeedbackTargetType,
    SubmitFeedbackRequest,
)
from feedback_manager.contracts.store import (
    GetFeedbackRequest,
    TransitionFeedbackRequest,
)
from mcp_capability_router import (
    CapabilityIdsRequest,
    CapabilityRequest,
    CapabilityType,
    ExecuteRequest,
    MCPRuntime,
    RefreshPolicy,
    RegisterServerRequest,
    RegistryListRequest,
    RuntimeConfig,
    ServerRequest,
)
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from psycopg_pool import ConnectionPool
from refresh_engine import RefreshEngine, RefreshEngineConfig, RefreshRequest

from agloom import (
    AgentConfig,
    ObservabilityConfig,
    PolicyExecutionRequest,
    TopologyConfig,
    create_agent,
)

from ..doubles import EventLog, HashEmbeddings, ScriptedChatModel
from ..support import (
    APP_ROOT,
    DOCUMENTS,
    INVESTIGATOR,
    MANAGER,
    OFFLINE_ANALYSIS,
    POSTGRES_URL,
    TARGET_SITE,
    compose,
    copy_workspace,
    idle_compliance,
    make_settings,
)
from .doubles import FakeServers, investigating, report

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        not POSTGRES_URL, reason="set EVIDENCE_TEST_DATABASE_URL to run"
    ),
]


def test_evidence_index_ranks_updates_and_deletes(pool: ConnectionPool) -> None:
    index = EvidenceIndex(pool, HashEmbeddings())
    index.initialize()
    index.upsert("ADR-101", "ADR-101", "ADR-101.md", "connection pool minimum forty")
    index.upsert("RUNBOOK-201", "RUNBOOK-201", "RUNBOOK-201.md", "stop the rollout")

    best = index.search("connection pool minimum", limit=1)[0]
    assert best.metadata["document_id"] == "ADR-101"
    assert best.metadata["capability_name"] == "semantic_change_search"
    assert 0 < best.metadata["score"] <= 1

    index.upsert("ADR-101", "ADR-101", "ADR-101.md", "updated rollout guidance")
    index.delete("RUNBOOK-201")
    [only] = index.search("anything", limit=5)
    assert only.page_content == "updated rollout guidance"
    assert table_counts(pool, TABLES)["documents"] == 1


async def test_feedback_store_honours_the_feedback_manager_contract(
    pool: ConnectionPool,
) -> None:
    store = PostgresFeedbackStore(pool, TABLES["feedback"])
    store.initialize()
    manager = FeedbackManager(FeedbackManagerConfig(store=store))
    submission = SubmitFeedbackRequest(
        source=FeedbackSource.HUMAN,
        category=FeedbackCategory.RATING,
        target=FeedbackTarget(type=FeedbackTargetType.THREAD, id="investigation-1"),
        payload={"rating": "down"},
        idempotency_key="investigation-1:down",
    )
    try:
        first = await manager.submit(submission)
        again = await manager.submit(submission)
        assert again.feedback_id == first.feedback_id

        received = await store.query(
            FeedbackQuery(
                target_type="thread",
                target_id="investigation-1",
                status=FeedbackStatus.RECEIVED,
            )
        )
        assert [event.feedback_id for event in received] == [first.feedback_id]

        acknowledged = await manager.acknowledge(
            FeedbackIdRequest(feedback_id=first.feedback_id)
        )
        assert acknowledged.status is FeedbackStatus.ACKNOWLEDGED
        stored = await store.get(GetFeedbackRequest(feedback_id=first.feedback_id))
        assert stored is not None
        assert stored.status is FeedbackStatus.ACKNOWLEDGED
        with pytest.raises(FeedbackConflictError):
            await store.transition(
                TransitionFeedbackRequest(
                    feedback_id=first.feedback_id,
                    status=FeedbackStatus.HANDLED,
                    expected=FeedbackStatus.RECEIVED,
                )
            )
        assert await store.get(GetFeedbackRequest(feedback_id=uuid4())) is None
    finally:
        await manager.aclose()


async def test_behavior_state_updates_are_durable(pool: ConnectionPool) -> None:
    store = PostgresBehaviorStateStore(pool)
    store.initialize()

    def bump(state: BehaviorState | None) -> BehaviorState:
        current = state or BehaviorState(pattern_id="repeated_tool_call", scope="s")
        return dataclasses.replace(
            current,
            count=current.count + 1,
            last_seen=datetime.now(UTC),
            version=current.version + 1,
        )

    await store.update("scope-1", bump)
    updated = await store.update("scope-1", bump)
    restored = await store.get("scope-1")

    assert restored == updated
    assert restored is not None
    assert restored.count == 2
    await store.delete("scope-1")
    assert await store.get("scope-1") is None


class TestPostgresBehaviorStateStoreConformance(BehaviorStateStoreContract):
    """The behaviorweave conformance suite against `PostgresBehaviorStateStore`."""

    @pytest.fixture(autouse=True)
    def _pool(self, pool: ConnectionPool) -> None:
        self.pool = pool

    async def make_store(self) -> PostgresBehaviorStateStore:
        await asyncio.to_thread(self._reset)
        return PostgresBehaviorStateStore(self.pool)

    def _reset(self) -> None:
        PostgresBehaviorStateStore(self.pool).initialize()
        with self.pool.connection() as connection:
            connection.execute("TRUNCATE engineering_behavior_state")


async def test_capability_registry_persists_mcp_discovery(pool: ConnectionPool) -> None:
    registry = PostgresCapabilityRegistry(pool)
    registry.initialize()
    servers = FakeServers().targets()
    async with MCPRuntime(RuntimeConfig(registry=registry)) as runtime:
        for server_id, target in servers.items():
            await runtime.register(
                RegisterServerRequest(
                    server_id=server_id,
                    target=target,
                    refresh=RefreshPolicy(on_register=True),
                )
            )
        echo = await runtime.execute(
            ExecuteRequest(
                capability_id="changes-everything:tool:echo",
                arguments={"message": "x"},
            )
        )
        assert echo.content[0].text == "Echo: x"

    stored = await registry.list()
    assert {item.server_id for item in stored} == set(servers)
    prompt = await registry.get(
        CapabilityRequest(capability_id="changes-everything:prompt:simple-prompt")
    )
    assert prompt is not None
    assert prompt.type is CapabilityType.PROMPT
    found = await registry.get_many(
        CapabilityIdsRequest(capability_ids=(prompt.capability_id, "missing"))
    )
    assert found == {prompt.capability_id: prompt}
    resources = await registry.list(RegistryListRequest(type=CapabilityType.RESOURCE))
    assert [item.uri for item in resources] == [
        "demo://resource/static/document/architecture.md"
    ]
    tools = await registry.list(
        RegistryListRequest(server_id="changes-filesystem", type=CapabilityType.TOOL)
    )
    assert {tool.name for tool in tools} == {
        "list_directory",
        "read_text_file",
        "write_file",
    }

    await registry.remove(
        CapabilityRequest(capability_id="changes-everything:tool:echo")
    )
    await registry.remove_server(ServerRequest(server_id="changes-playwright"))
    remaining = {item.capability_id for item in await registry.list()}
    assert "changes-everything:tool:echo" not in remaining
    assert not any(item.startswith("changes-playwright") for item in remaining)


async def test_refresh_state_survives_restarts(
    pool: ConnectionPool, tmp_path: Path
) -> None:
    index = EvidenceIndex(pool, HashEmbeddings())
    index.initialize()
    store = PostgresRefreshStore(pool, TABLES["refresh_states"])
    store.initialize()
    workspace = copy_workspace(
        APP_ROOT / "workspace" / "changes", tmp_path / "workspace", DOCUMENTS
    )

    def engine() -> RefreshEngine:
        return RefreshEngine(
            RefreshEngineConfig(
                source=WorkspaceSource(workspace),
                operation=IndexOperation(index),
                store=store,
            )
        )

    first = engine()
    try:
        initial = await first.refresh(RefreshRequest())
    finally:
        await first.close()
    restarted = engine()
    try:
        unchanged = await restarted.refresh(RefreshRequest())
        (workspace / "ADR-101.md").write_text(
            "# ADR-101\n\nNew minimum.", encoding="utf-8"
        )
        modified = await restarted.refresh(RefreshRequest())
    finally:
        await restarted.close()

    assert initial.added_count == 3
    assert unchanged.refreshed_count == 0
    assert unchanged.unchanged_count == 3
    assert modified.modified_count == 1
    assert len(await store.load_all()) == 3


async def test_provenance_store_records_an_explained_agent_run(
    pool: ConnectionPool,
) -> None:
    store = PostgresProvenanceStore(pool)
    store.initialize()
    assert isinstance(store, ProvenanceStoreContract)
    explainability = XAIRuntime(XAIConfig(application_id="eci", tenant_id="t"))
    explainability.register(store)
    agent = create_agent(
        AgentConfig(
            model=ScriptedChatModel(responder=lambda call: "The pool is too small."),
            topology=TopologyConfig(pattern="react"),
            observability=ObservabilityConfig(explainability=explainability),
        )
    )
    try:
        await agent.ainvoke("Summarize the release risk.")
    finally:
        agent.close()
        await explainability.close()

    records = [
        item
        async for item in store.query(StoreFilter(application_id="eci", tenant_id="t"))
    ]
    executions = [item for item in records if isinstance(item, Execution)]
    assert executions
    lookup = RecordLookup(
        entity_id=str(executions[0].id), context=executions[0].context
    )
    fetched = await store.get(lookup)
    assert isinstance(fetched, Execution)
    assert fetched.id == executions[0].id
    links = [item for item in records if isinstance(item, ProvenanceLink)]
    for link in links:
        parents = await store.parents(
            RecordLookup(entity_id=str(link.target_id), context=link.context)
        )
        children = await store.children(
            RecordLookup(entity_id=str(link.source_id), context=link.context)
        )
        assert link in parents
        assert link in children
    only_executions = [
        item
        async for item in store.query(
            StoreFilter(application_id="eci", tenant_id="t", item_type=Execution)
        )
    ]
    assert only_executions == executions
    assert [
        item
        async for item in store.query(StoreFilter(application_id="eci", tenant_id="x"))
    ] == []
    assert await store.delete_run(executions[0].context) > 0
    assert await store.get(lookup) is None


class TestPostgresProvenanceStoreConformance(ProvenanceStoreConformance):
    """The agxai conformance suite against `PostgresProvenanceStore`."""

    @pytest.fixture(autouse=True)
    def _pool(self, pool: ConnectionPool) -> None:
        self.pool = pool

    async def make_store(self) -> PostgresProvenanceStore:
        await asyncio.to_thread(self._reset)
        return PostgresProvenanceStore(self.pool)

    def _reset(self) -> None:
        PostgresProvenanceStore(self.pool).initialize()
        with self.pool.connection() as connection:
            connection.execute("TRUNCATE engineering_xai_records")


async def test_investigations_and_release_register(pool: ConnectionPool) -> None:
    log = InvestigationLog(pool)
    log.initialize()
    register = ReleaseRegister(pool)
    register.initialize()
    investigation = Investigation(
        investigation_id=uuid4(),
        question="Ready?",
        report=report(),
        mcp_checks={"filesystem": "verified"},
        release_decision=ReleaseDecision(status="awaiting_approval", action_id="a-1"),
        created_at=datetime.now(UTC),
    )
    await log.save(investigation)
    updated = await log.update_decision(
        investigation.investigation_id, ReleaseDecision(status="rejected")
    )

    assert updated is not None
    assert (await log.get(investigation.investigation_id)) == updated
    assert (
        await log.update_decision(uuid4(), ReleaseDecision(status="rejected")) is None
    )

    arguments = {
        "investigation_id": str(investigation.investigation_id),
        "decision": "no_go",
        "risk": "high",
        "summary": "Pool below the minimum.",
        "citations": ["ADR-101"],
    }
    first = await register.ainvoke(arguments)
    second = await register.ainvoke(arguments)
    assert first == second
    assert table_counts(pool, TABLES)["release_decisions"] == 1


async def test_postgres_policy_store_publishes_approved_decisions_once(
    pool: ConnectionPool,
) -> None:
    store = PostgresRuntimeStore(
        POSTGRES_URL, schema="agentbarrier", create_schema=True, migrate=True
    )
    manager = policy_manager(
        store, runtime_policy(target_site_url=TARGET_SITE, approval_ttl_seconds=600)
    )
    published: list[str] = []

    async def publish() -> dict[str, str]:
        published.append("go")
        return {"recorded_at": datetime.now(UTC).isoformat()}

    arguments = {
        "investigation_id": "inv-pg",
        "decision": "go",
        "risk": "low",
        "summary": "Evidence complete.",
        "citations": ["RELEASE-301"],
    }
    try:
        with pytest.raises(ApprovalRequired) as pending:
            await manager.aexecute(
                PolicyExecutionRequest(
                    tool_name=RELEASE_DECISION, arguments=arguments, operation=publish
                )
            )
        store.decide(
            pending.value.action.action_id, Decision.APPROVE, decided_by="manager"
        )
        await manager.aexecute(
            PolicyExecutionRequest(
                tool_name=RELEASE_DECISION, arguments=arguments, operation=publish
            )
        )
        await manager.aexecute(
            PolicyExecutionRequest(
                tool_name=RELEASE_DECISION, arguments=arguments, operation=publish
            )
        )
    finally:
        store.close()

    assert published == ["go"]


def test_production_wiring_persists_an_investigation(
    pool: ConnectionPool, tmp_path: Path
) -> None:
    settings = make_settings(tmp_path, DATABASE_URL=POSTGRES_URL)
    embeddings = HashEmbeddings()

    @asynccontextmanager
    async def runtime() -> AsyncIterator[Runtime]:
        async with AsyncExitStack() as stack:
            store = PostgresRuntimeStore(
                POSTGRES_URL, schema="agentbarrier", create_schema=True, migrate=True
            )
            stack.callback(store.close)

            def investigations(
                settings: Settings, telemetry: AppTelemetry
            ) -> AbstractAsyncContextManager[ChangesRuntime]:
                return open_runtime(
                    settings,
                    postgres_backends(pool, store, embeddings),
                    model=ScriptedChatModel(responder=investigating(report("go"))),
                    embeddings=embeddings,
                    mcp_targets=FakeServers().targets(),
                    telemetry=telemetry,
                    context_analysis=OFFLINE_ANALYSIS,
                )

            yield await stack.enter_async_context(
                compose(
                    settings,
                    compliance=idle_compliance(store),
                    changes=investigations,
                    events=EventLog(),
                    metrics=InMemoryMetricReader(),
                )
            )

    with TestClient(create_app(runtime), headers=INVESTIGATOR) as client:
        body = client.post(
            "/api/changes/investigate", json={"question": "Ready to deploy?"}
        )
        assert body.status_code == 200, body.text
        investigation_id = body.json()["investigation_id"]
        assert body.json()["release_decision"]["status"] == "awaiting_approval"
        approved = client.post(
            f"/api/changes/investigations/{investigation_id}/approval",
            json={"approve": True},
            headers=MANAGER,
        )
        health = client.get("/api/changes/health").json()

    assert approved.json()["release_decision"]["status"] == "recorded"
    assert approved.json()["release_decision"]["decided_by"] == "max"
    counts = health["database"]
    assert counts["documents"] == 3
    assert counts["investigations"] == 1
    assert counts["release_decisions"] == 1
    assert counts["mcp_capabilities"] > 0
    assert counts["refresh_states"] == 3
    assert counts["xai_records"] > 0
