"""Offline fixtures: the real application composed with in-memory stores, a
SQLite agentbarrier store, in-process MCP servers, and a scripted model."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from agentbarrier.runtime import SQLiteRuntimeStore
from agxai import InMemoryProvenanceStore
from backend.app import create_app
from backend.changes.runtime import Runtime as ChangesRuntime
from backend.changes.runtime import open_runtime
from backend.observability import AppTelemetry
from backend.runtime import Runtime
from backend.settings import Settings
from fastapi import FastAPI
from feedback_manager.storage import InMemoryFeedbackStore
from langchain_core.messages import AIMessage
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from ..doubles import Call, EventLog, ScriptedChatModel, metric_value
from ..support import (
    OFFLINE_ANALYSIS,
    changes_backends,
    compose,
    idle_compliance,
    make_settings,
)
from .doubles import (
    FakeServers,
    KeywordEmbeddings,
    MemoryEvidence,
    MemoryInvestigations,
    MemoryReleaseRegister,
    investigating,
    report,
)

NO_GO = investigating(report())


@dataclass
class Harness:
    """An offline investigator and everything a test inspects."""

    settings: Settings
    workspace: Path
    policy_store: SQLiteRuntimeStore
    responder: Callable[[Call], AIMessage | str] | None
    evidence: MemoryEvidence = field(default_factory=MemoryEvidence)
    investigations: MemoryInvestigations = field(default_factory=MemoryInvestigations)
    register: MemoryReleaseRegister = field(default_factory=MemoryReleaseRegister)
    feedback: InMemoryFeedbackStore = field(default_factory=InMemoryFeedbackStore)
    provenance: InMemoryProvenanceStore = field(default_factory=InMemoryProvenanceStore)
    servers: FakeServers = field(default_factory=FakeServers)
    events: EventLog = field(default_factory=EventLog)
    model: ScriptedChatModel | None = None
    metrics: InMemoryMetricReader | None = None

    def __post_init__(self) -> None:
        if self.responder is not None:
            self.model = ScriptedChatModel(responder=self.responder)

    def open(
        self, settings: Settings, telemetry: AppTelemetry
    ) -> AbstractAsyncContextManager[ChangesRuntime]:
        return open_runtime(
            settings,
            changes_backends(
                self.policy_store,
                evidence=self.evidence,
                feedback=self.feedback,
                provenance=self.provenance,
                investigations=self.investigations,
                register=self.register,
            ),
            model=self.model,
            embeddings=KeywordEmbeddings(),
            mcp_targets=self.servers.targets(),
            telemetry=telemetry,
            context_analysis=OFFLINE_ANALYSIS,
        )

    @asynccontextmanager
    async def runtime(self) -> AsyncIterator[Runtime]:
        self.metrics = InMemoryMetricReader()
        async with compose(
            self.settings,
            compliance=idle_compliance(self.policy_store),
            changes=self.open,
            events=self.events,
            metrics=self.metrics,
        ) as runtime:
            yield runtime

    def app(self) -> FastAPI:
        return create_app(self.runtime)

    def metric(self, name: str, **attributes: str) -> float:
        assert self.metrics is not None
        return metric_value(self.metrics, name, attributes)


HarnessFactory = Callable[..., Harness]


@pytest.fixture
def make_harness(tmp_path: Path) -> Iterator[HarnessFactory]:
    """Build harnesses; the default model searches once and answers no-go."""
    stores: list[SQLiteRuntimeStore] = []

    def build(
        responder: Callable[[Call], AIMessage | str] | None = NO_GO,
    ) -> Harness:
        settings = make_settings(tmp_path)
        store = SQLiteRuntimeStore(tmp_path / f"agentbarrier-{len(stores)}.db")
        stores.append(store)
        return Harness(
            settings=settings,
            workspace=settings.changes_workspace,
            policy_store=store,
            responder=responder,
        )

    yield build
    for store in stores:
        store.close()
