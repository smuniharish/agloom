"""Offline fixtures: the real application composed with in-memory stores, a
SQLite agentbarrier store, in-process MCP servers, and a scripted model."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from agentbarrier.runtime import SQLiteRuntimeStore
from backend.app import create_app
from backend.compliance.runtime import Runtime as ComplianceRuntime
from backend.compliance.runtime import open_runtime
from backend.observability import AUDITS_METRIC, AppTelemetry
from backend.runtime import Runtime
from backend.settings import Settings
from fastapi import FastAPI
from feedback_manager.storage import InMemoryFeedbackStore
from langchain_core.messages import AIMessage
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from ..doubles import Call, EventLog, ScriptedChatModel, metric_value
from ..support import (
    OFFLINE_ANALYSIS,
    PUBLIC_ADDRESS,
    FakeDns,
    compliance_backends,
    compose,
    idle_changes,
    make_settings,
    url_check,
)
from .doubles import (
    FakeServers,
    MemoryAudits,
    MemoryPolicies,
    MemoryRegister,
    auditing,
    report,
)

FAILING = auditing(report())


@dataclass
class Harness:
    """An offline auditor and everything a test inspects."""

    settings: Settings
    policies_file: Path
    policy_store: SQLiteRuntimeStore
    responder: Callable[[Call], AIMessage | str] | None
    policies: MemoryPolicies = field(default_factory=MemoryPolicies)
    audits: MemoryAudits = field(default_factory=MemoryAudits)
    register: MemoryRegister = field(default_factory=MemoryRegister)
    feedback: InMemoryFeedbackStore = field(default_factory=InMemoryFeedbackStore)
    servers: FakeServers = field(default_factory=FakeServers)
    events: EventLog = field(default_factory=EventLog)
    dns: FakeDns = field(
        default_factory=lambda: FakeDns({"target-site": [PUBLIC_ADDRESS]})
    )
    redirects: dict[str, str] = field(default_factory=dict)
    model: ScriptedChatModel | None = None
    metrics: InMemoryMetricReader | None = None

    def __post_init__(self) -> None:
        if self.responder is not None:
            self.model = ScriptedChatModel(responder=self.responder)

    def open(
        self, settings: Settings, telemetry: AppTelemetry
    ) -> AbstractAsyncContextManager[ComplianceRuntime]:
        return open_runtime(
            settings,
            compliance_backends(
                self.policy_store,
                policies=self.policies,
                feedback=self.feedback,
                audits=self.audits,
                register=self.register,
            ),
            model=self.model,
            mcp_targets=self.servers.targets(),
            telemetry=telemetry,
            check_url=url_check(settings, self.dns, self.redirects),
            context_analysis=OFFLINE_ANALYSIS,
        )

    @asynccontextmanager
    async def runtime(self) -> AsyncIterator[Runtime]:
        self.metrics = InMemoryMetricReader()
        async with compose(
            self.settings,
            compliance=self.open,
            changes=idle_changes(self.policy_store),
            events=self.events,
            metrics=self.metrics,
        ) as runtime:
            yield runtime

    def app(self) -> FastAPI:
        return create_app(self.runtime)

    def metric(self, name: str, **attributes: str) -> float:
        assert self.metrics is not None
        return metric_value(self.metrics, name, attributes)

    def audits_counted(self, verdict: str) -> float:
        return self.metric(AUDITS_METRIC, verdict=verdict)


HarnessFactory = Callable[..., Harness]


@pytest.fixture
def make_harness(tmp_path: Path) -> Iterator[HarnessFactory]:
    """Build harnesses; the default model searches once and answers fail."""
    stores: list[SQLiteRuntimeStore] = []

    def build(
        responder: Callable[[Call], AIMessage | str] | None = FAILING,
    ) -> Harness:
        settings = make_settings(tmp_path)
        store = SQLiteRuntimeStore(tmp_path / f"agentbarrier-{len(stores)}.db")
        stores.append(store)
        return Harness(
            settings=settings,
            policies_file=settings.policies_file,
            policy_store=store,
            responder=responder,
        )

    yield build
    for store in stores:
        store.close()
