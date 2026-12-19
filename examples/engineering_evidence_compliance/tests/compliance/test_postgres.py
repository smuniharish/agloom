"""PostgreSQL persistence of the compliance audits area.

These tests need a disposable PostgreSQL database with pgvector; they drop and
recreate the application tables. Set `EVIDENCE_TEST_DATABASE_URL`, for
example to a `pgvector/pgvector:pg18` container.
"""

from __future__ import annotations

import json
import shutil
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
from backend.app import create_app
from backend.compliance.governance import RECORD_AUDIT, policy_manager, runtime_policy
from backend.compliance.models import Audit, ComplianceRecord
from backend.compliance.policies import IndexOperation, PolicyFileSource, PolicyIndex
from backend.compliance.runtime import Runtime as ComplianceRuntime
from backend.compliance.runtime import open_runtime, postgres_backends
from backend.compliance.stores import TABLES, AuditLog, ComplianceRegister
from backend.observability import AppTelemetry
from backend.runtime import Runtime
from backend.settings import Settings
from backend.stores import PostgresFeedbackStore, PostgresRefreshStore, table_counts
from fastapi.testclient import TestClient
from feedback_manager import (
    ExecutionContext,
    FeedbackCategory,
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
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from psycopg_pool import ConnectionPool
from refresh_engine import RefreshEngine, RefreshEngineConfig, RefreshRequest

from agloom import PolicyExecutionRequest

from ..doubles import EventLog, HashEmbeddings, ScriptedChatModel
from ..support import (
    APP_ROOT,
    AUDITOR,
    OFFICER,
    OFFLINE_ANALYSIS,
    POSTGRES_URL,
    PUBLIC_ADDRESS,
    FakeDns,
    compose,
    idle_changes,
    make_settings,
    url_check,
)
from .doubles import FakeServers, auditing, report

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        not POSTGRES_URL, reason="set EVIDENCE_TEST_DATABASE_URL to run"
    ),
]


def policies_copy(tmp_path: Path) -> Path:
    path = tmp_path / "policies.json"
    shutil.copyfile(APP_ROOT / "data" / "policies.json", path)
    return path


def test_policy_index_ranks_filters_and_deletes(pool: ConnectionPool) -> None:
    index = PolicyIndex(pool, HashEmbeddings())
    index.initialize()
    index.upsert("P-LABELS", "Labels", "inputs need meaningful labels")
    index.upsert("P-HTTPS", "Transport", "forms must use https transport")

    best = index.search("meaningful labels for inputs", limit=1)[0]
    assert best.policy_id == "P-LABELS"
    assert 0 <= best.similarity <= 1
    filtered = index.search("anything", policy_ids=["P-HTTPS"])
    assert [item.policy_id for item in filtered] == ["P-HTTPS"]

    index.delete("P-HTTPS")
    assert [item.policy_id for item in index.search("anything")] == ["P-LABELS"]


async def test_policy_refresh_survives_restarts(
    pool: ConnectionPool, tmp_path: Path
) -> None:
    index = PolicyIndex(pool, HashEmbeddings())
    index.initialize()
    store = PostgresRefreshStore(pool, TABLES["refresh_states"])
    store.initialize()
    path = policies_copy(tmp_path)

    def engine() -> RefreshEngine:
        return RefreshEngine(
            RefreshEngineConfig(
                source=PolicyFileSource(path),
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
        policies = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(policies[1:]), encoding="utf-8")
        removed = await restarted.refresh(RefreshRequest())
    finally:
        await restarted.close()

    assert initial.added_count == 3
    assert unchanged.unchanged_count == 3
    assert removed.deleted_count == 1
    assert table_counts(pool, TABLES)["policies"] == 2
    assert len(await store.load_all()) == 2


async def test_feedback_store_honours_the_feedback_manager_contract(
    pool: ConnectionPool,
) -> None:
    store = PostgresFeedbackStore(pool, TABLES["feedback"])
    store.initialize()
    manager = FeedbackManager(FeedbackManagerConfig(store=store))
    target = FeedbackTarget(type=FeedbackTargetType.THREAD, id="audit-1")

    def submission(tenant_id: str | None = None) -> SubmitFeedbackRequest:
        return SubmitFeedbackRequest(
            source=FeedbackSource.HUMAN,
            category=FeedbackCategory.CORRECTION,
            target=target,
            payload={"rating": "down", "correction": "Labels are present."},
            execution_context=(
                ExecutionContext(tenant_id=tenant_id) if tenant_id else None
            ),
            idempotency_key="audit-1:down",
        )

    try:
        first = await manager.submit(submission())
        again = await manager.submit(submission())
        tenant = await manager.submit(submission("tenant-a"))
        assert again.feedback_id == first.feedback_id
        assert tenant.feedback_id != first.feedback_id
        acknowledged = await manager.acknowledge(
            FeedbackIdRequest(feedback_id=first.feedback_id)
        )
        assert acknowledged.status is FeedbackStatus.ACKNOWLEDGED
        found = await store.query(
            FeedbackQuery(
                target_type="thread",
                target_id="audit-1",
                unscoped_only=True,
                newest_first=True,
            )
        )
        assert [event.status for event in found] == [FeedbackStatus.ACKNOWLEDGED]
        scoped = await store.query(
            FeedbackQuery(idempotency_key="audit-1:down", tenant_id="tenant-a")
        )
        assert [event.feedback_id for event in scoped] == [tenant.feedback_id]
    finally:
        await manager.aclose()


async def test_audit_log_and_compliance_register(pool: ConnectionPool) -> None:
    log = AuditLog(pool)
    log.initialize()
    register = ComplianceRegister(pool)
    register.initialize()
    audit = Audit(
        audit_id=uuid4(),
        url="http://target-site/",
        report=report(),
        evidence=[],
        mcp_checks={"playwright": "verified"},
        record=ComplianceRecord(status="awaiting_approval", action_id="a-1"),
        created_at=datetime.now(UTC),
    )
    await log.save(audit)
    updated = await log.update_record(
        audit.audit_id, ComplianceRecord(status="rejected")
    )
    assert updated is not None
    assert (await log.get(audit.audit_id)) == updated

    arguments = {
        "audit_id": str(audit.audit_id),
        "url": audit.url,
        "verdict": "fail",
        "summary": "Labels are missing.",
        "policy_ids": ["WEB-ACCESS-001"],
    }
    assert await register.ainvoke(arguments) == await register.ainvoke(arguments)
    assert table_counts(pool, TABLES)["register"] == 1


async def test_postgres_policy_store_records_approved_passes_once(
    pool: ConnectionPool,
) -> None:
    store = PostgresRuntimeStore(
        POSTGRES_URL, schema="agentbarrier", create_schema=True, migrate=True
    )
    manager = policy_manager(store, runtime_policy(approval_ttl_seconds=600))
    published: list[str] = []

    async def publish() -> dict[str, str]:
        published.append("pass")
        return {"recorded_at": datetime.now(UTC).isoformat()}

    arguments = {
        "audit_id": "audit-pg",
        "url": "https://example.com/",
        "verdict": "pass",
        "summary": "Compliant.",
        "policy_ids": ["WEB-ACCESS-001"],
    }
    try:
        with pytest.raises(ApprovalRequired) as pending:
            await manager.aexecute(
                PolicyExecutionRequest(
                    tool_name=RECORD_AUDIT, arguments=arguments, operation=publish
                )
            )
        store.decide(
            pending.value.action.action_id, Decision.APPROVE, decided_by="officer"
        )
        await manager.aexecute(
            PolicyExecutionRequest(
                tool_name=RECORD_AUDIT, arguments=arguments, operation=publish
            )
        )
        await manager.aexecute(
            PolicyExecutionRequest(
                tool_name=RECORD_AUDIT, arguments=arguments, operation=publish
            )
        )
    finally:
        store.close()

    assert published == ["pass"]


def test_production_wiring_persists_an_audit(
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

            def audits(
                settings: Settings, telemetry: AppTelemetry
            ) -> AbstractAsyncContextManager[ComplianceRuntime]:
                return open_runtime(
                    settings,
                    postgres_backends(pool, store, embeddings),
                    model=ScriptedChatModel(responder=auditing(report("pass"))),
                    mcp_targets=FakeServers().targets(),
                    telemetry=telemetry,
                    context_analysis=OFFLINE_ANALYSIS,
                    check_url=url_check(
                        settings, FakeDns({"target-site": [PUBLIC_ADDRESS]})
                    ),
                )

            yield await stack.enter_async_context(
                compose(
                    settings,
                    compliance=audits,
                    changes=idle_changes(store),
                    events=EventLog(),
                    metrics=InMemoryMetricReader(),
                )
            )

    with TestClient(create_app(runtime), headers=AUDITOR) as client:
        body = client.post(
            "/api/compliance/audits", json={"url": "http://target-site/"}
        )
        assert body.status_code == 200, body.text
        audit_id = body.json()["audit_id"]
        assert body.json()["record"]["status"] == "awaiting_approval"
        approved = client.post(
            f"/api/compliance/audits/{audit_id}/approval",
            json={"approve": True},
            headers=OFFICER,
        )
        client.post(
            f"/api/compliance/audits/{audit_id}/feedback",
            json={"rating": "up", "correction": None},
        )
        health = client.get("/api/compliance/health").json()

    assert approved.json()["record"]["status"] == "recorded"
    assert approved.json()["record"]["decided_by"] == "olu"
    assert health["database"] == {
        "policies": 3,
        "refresh_states": 3,
        "audits": 1,
        "register": 1,
        "feedback": 1,
    }
