"""Offline composition of the whole application for both areas' tests.

Each test drives one area with its doubles while the other area runs with
in-memory stores, no model, and no MCP servers, exactly as the application
composes both areas around one set of observers and one agentbarrier store.
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import socket
from collections.abc import AsyncIterator, Callable, Iterable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

from agentbarrier.runtime import RuntimeStore
from agxai import InMemoryProvenanceStore
from backend.auth import token_digest
from backend.changes import runtime as changes_runtime
from backend.compliance import runtime as compliance_runtime
from backend.compliance.auditor import UrlCheck
from backend.observability import AppTelemetry, start_telemetry
from backend.runtime import Runtime
from backend.settings import Settings
from behaviorweave import InMemoryBehaviorStateStore
from contextsage import AnalysisConfig, ParsingOptions
from feedback_manager.storage import InMemoryFeedbackStore
from mcp_capability_router import InMemoryRegistry
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from refresh_engine import InMemoryStateStore

from .changes.doubles import (
    KeywordEmbeddings,
    MemoryEvidence,
    MemoryInvestigations,
    MemoryReleaseRegister,
)
from .compliance.doubles import MemoryAudits, MemoryPolicies, MemoryRegister
from .doubles import EventLog

APP_ROOT = Path(__file__).resolve().parent.parent
TARGET_SITE = "http://release-status.test"
DOCUMENTS = ("ADR-101.md", "RELEASE-301.md", "RUNBOOK-201.md")
# ContextSage's default code detector downloads tree-sitter grammars.
OFFLINE_ANALYSIS = AnalysisConfig(parsing=ParsingOptions(code_detector=None))
# A disposable PostgreSQL database with pgvector; its tables are dropped.
POSTGRES_URL = os.environ.get("EVIDENCE_TEST_DATABASE_URL", "")

ALL_ROLES = ["auditor", "compliance_officer", "investigator", "release_manager"]
# subject -> (tenant, roles); each principal's bearer token is f"{subject}-token".
PRINCIPALS: dict[str, tuple[str, list[str]]] = {
    "ada": ("demo", ["auditor"]),
    "olu": ("demo", ["compliance_officer"]),
    "ivy": ("demo", ["investigator"]),
    "max": ("demo", ["release_manager"]),
    "sam": ("demo", ALL_ROLES),
    "eve": ("other", ALL_ROLES),
}
API_PRINCIPALS = json.dumps(
    [
        {
            "subject": subject,
            "tenant": tenant,
            "roles": roles,
            "token_sha256": token_digest(f"{subject}-token"),
        }
        for subject, (tenant, roles) in PRINCIPALS.items()
    ]
)


def bearer(subject: str) -> dict[str, str]:
    """Return the Authorization header of a configured test principal."""
    return {"Authorization": f"Bearer {subject}-token"}


AUDITOR = bearer("ada")
OFFICER = bearer("olu")
INVESTIGATOR = bearer("ivy")
MANAGER = bearer("max")
EVERY_ROLE = bearer("sam")
OTHER_TENANT = bearer("eve")
PUBLIC_ADDRESS = "93.184.215.14"


class FakeDns:
    """A resolver with fixed answers; unknown hosts do not resolve."""

    def __init__(self, answers: Mapping[str, Sequence[str]] | None = None) -> None:
        self.answers = {name: list(found) for name, found in (answers or {}).items()}
        self.queries: list[str] = []

    async def __call__(self, host: str, port: int) -> list[str]:
        del port
        self.queries.append(host)
        if host not in self.answers:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return list(self.answers[host])


def url_check(
    settings: Settings, dns: FakeDns, redirects: Mapping[str, str] | None = None
) -> UrlCheck:
    """Check URLs with the configured policy, `dns`, and scripted redirects."""
    policy = settings.url_policy(dns)
    hops = redirects if redirects is not None else {}

    async def probe(url: str) -> str | None:
        return hops.get(url)

    return lambda url: policy.follow(url, probe)


AreaOpener = Callable[[Settings, AppTelemetry], AbstractAsyncContextManager[Any]]


def copy_workspace(source: Path, destination: Path, names: Iterable[str]) -> Path:
    """Copy selected workspace documents into a writable folder."""
    destination.mkdir(parents=True, exist_ok=True)
    for name in names:
        (destination / name).write_text(
            (source / name).read_text(encoding="utf-8"), encoding="utf-8"
        )
    return destination


def make_settings(tmp_path: Path, **overrides: str) -> Settings:
    """Return settings over writable copies of the policies and the workspace."""
    policies_file = tmp_path / "policies.json"
    if not policies_file.exists():
        shutil.copyfile(APP_ROOT / "data" / "policies.json", policies_file)
    workspace = copy_workspace(
        APP_ROOT / "workspace" / "changes", tmp_path / "workspace", DOCUMENTS
    )
    return Settings.from_environment(
        {
            "DATABASE_URL": "postgresql://tests.invalid/unused",
            "POLICIES_FILE": str(policies_file),
            "COMPLIANCE_WORKSPACE_DIR": str(APP_ROOT / "workspace" / "compliance"),
            "CHANGES_WORKSPACE_DIR": str(workspace),
            "TARGET_SITE_URL": TARGET_SITE,
            "BROWSER_OUTPUT_DIR": str(tmp_path / "browser"),
            "APPROVAL_TTL_SECONDS": "3600",
            "METRICS_ENABLED": "true",
            "API_PRINCIPALS": API_PRINCIPALS,
            **overrides,
        }
    )


def compliance_backends(
    policy_store: RuntimeStore,
    *,
    policies: MemoryPolicies | None = None,
    feedback: InMemoryFeedbackStore | None = None,
    audits: MemoryAudits | None = None,
    register: MemoryRegister | None = None,
) -> compliance_runtime.Backends:
    """Return in-memory compliance persistence."""
    policies = policies if policies is not None else MemoryPolicies()
    return compliance_runtime.Backends(
        policies=policies,
        feedback=feedback if feedback is not None else InMemoryFeedbackStore(),
        refresh=InMemoryStateStore(),
        policy=policy_store,
        audits=audits if audits is not None else MemoryAudits(),
        register=register if register is not None else MemoryRegister(),
        counts=lambda: {"policies": len(policies.policies)},
    )


def changes_backends(
    policy_store: RuntimeStore,
    *,
    evidence: MemoryEvidence | None = None,
    feedback: InMemoryFeedbackStore | None = None,
    provenance: InMemoryProvenanceStore | None = None,
    investigations: MemoryInvestigations | None = None,
    register: MemoryReleaseRegister | None = None,
) -> changes_runtime.Backends:
    """Return in-memory change investigation persistence."""
    evidence = evidence if evidence is not None else MemoryEvidence()
    return changes_runtime.Backends(
        evidence=evidence,
        feedback=feedback if feedback is not None else InMemoryFeedbackStore(),
        behavior=InMemoryBehaviorStateStore(),
        mcp_registry=InMemoryRegistry(),
        refresh=InMemoryStateStore(),
        provenance=provenance if provenance is not None else InMemoryProvenanceStore(),
        policy=policy_store,
        investigations=(
            investigations if investigations is not None else MemoryInvestigations()
        ),
        release_register=register if register is not None else MemoryReleaseRegister(),
        counts=lambda: {"documents": len(evidence.documents)},
    )


def idle_compliance(policy_store: RuntimeStore) -> AreaOpener:
    """Open the compliance area without a model or MCP servers."""

    def opener(
        settings: Settings, telemetry: AppTelemetry
    ) -> AbstractAsyncContextManager[compliance_runtime.Runtime]:
        return compliance_runtime.open_runtime(
            settings,
            compliance_backends(policy_store),
            model=None,
            mcp_targets={},
            telemetry=telemetry,
            check_url=url_check(settings, FakeDns()),
            context_analysis=OFFLINE_ANALYSIS,
        )

    return opener


def idle_changes(policy_store: RuntimeStore) -> AreaOpener:
    """Open the change investigations area without a model or MCP servers."""

    def opener(
        settings: Settings, telemetry: AppTelemetry
    ) -> AbstractAsyncContextManager[changes_runtime.Runtime]:
        return changes_runtime.open_runtime(
            settings,
            changes_backends(policy_store),
            model=None,
            embeddings=KeywordEmbeddings(),
            mcp_targets={},
            telemetry=telemetry,
            context_analysis=OFFLINE_ANALYSIS,
        )

    return opener


@asynccontextmanager
async def compose(
    settings: Settings,
    *,
    compliance: AreaOpener,
    changes: AreaOpener,
    events: EventLog,
    metrics: InMemoryMetricReader,
) -> AsyncIterator[Runtime]:
    """Run both areas around one telemetry that records into `events`."""
    telemetry = start_telemetry(settings, environ={}, metric_readers=(metrics,))
    telemetry = dataclasses.replace(telemetry, observers=(*telemetry.observers, events))
    async with AsyncExitStack() as stack:
        stack.callback(telemetry.shutdown)
        audits = await stack.enter_async_context(compliance(settings, telemetry))
        investigations = await stack.enter_async_context(changes(settings, telemetry))
        yield Runtime(
            settings=settings,
            telemetry=telemetry,
            compliance=audits,
            changes=investigations,
        )
