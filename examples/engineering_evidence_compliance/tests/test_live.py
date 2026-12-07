"""End-to-end runs of both areas against a real model, MCP servers, and browser.

Select with `-m live`. Needs `EXPLABS_API_KEY` (and optionally
`EXPLABS_BASE_URL` and `EXPLABS_MODEL`), Node.js for the `npx` MCP servers, and
a browser for Playwright MCP, chosen with `BROWSER_CHANNEL` or
`BROWSER_EXECUTABLE`. Storage stays in memory; the bundled `target/` pages are
served locally and allowlisted for the egress proxy the browser must use.
"""

from __future__ import annotations

import os
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from agentbarrier.runtime import SQLiteRuntimeStore
from backend.app import create_app
from backend.changes import mcp_servers as changes_servers
from backend.changes import runtime as changes_runtime
from backend.common import chat_model
from backend.compliance import mcp_servers as compliance_servers
from backend.compliance import runtime as compliance_runtime
from backend.egress import EgressProxy, ProxiedProbe
from backend.observability import AppTelemetry
from backend.runtime import Runtime
from backend.settings import Settings
from fastapi.testclient import TestClient
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from .changes.doubles import KeywordEmbeddings
from .doubles import EventLog
from .support import (
    APP_ROOT,
    AUDITOR,
    INVESTIGATOR,
    MANAGER,
    OFFICER,
    OFFLINE_ANALYSIS,
    changes_backends,
    compliance_backends,
    compose,
    make_settings,
)

pytestmark = [
    pytest.mark.live,
    # Above the application's own 240 s audit and investigation timeouts.
    pytest.mark.timeout(600),
    pytest.mark.skipif(
        not os.environ.get("EXPLABS_API_KEY"), reason="set EXPLABS_API_KEY to run"
    ),
]

PASSED_THROUGH = (
    "EXPLABS_BASE_URL",
    "EXPLABS_MODEL",
    "MCP_SERVER_LAUNCHER",
    "BROWSER_CHANNEL",
    "BROWSER_EXECUTABLE",
    "BROWSER_SANDBOX",
)


@pytest.fixture(scope="module")
def target_site() -> Iterator[str]:
    """Serve the bundled target pages on a free local port."""
    handler = partial(SimpleHTTPRequestHandler, directory=str(APP_ROOT / "target"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def client(tmp_path: Path, target_site: str) -> Iterator[TestClient]:
    """The application with the real model, MCP servers, and browser."""
    environment = {
        name: os.environ[name] for name in PASSED_THROUGH if name in os.environ
    }
    settings = make_settings(
        tmp_path,
        TARGET_SITE_URL=f"{target_site}/changes",
        EGRESS_INTERNAL_HOSTS=target_site.removeprefix("http://"),
        **environment,
    )
    store = SQLiteRuntimeStore(tmp_path / "agentbarrier.db")
    policy = settings.url_policy()

    @asynccontextmanager
    async def runtime() -> AsyncIterator[Runtime]:
        async with EgressProxy(policy) as proxy:
            probe = ProxiedProbe(proxy.url)

            def audits(
                settings: Settings, telemetry: AppTelemetry
            ) -> AbstractAsyncContextManager[compliance_runtime.Runtime]:
                return compliance_runtime.open_runtime(
                    settings,
                    compliance_backends(store),
                    model=chat_model(settings, timeout=90),
                    mcp_targets=compliance_servers.server_targets(settings, proxy.url),
                    telemetry=telemetry,
                    context_analysis=OFFLINE_ANALYSIS,
                    check_url=lambda url: policy.follow(url, probe),
                )

            def investigations(
                settings: Settings, telemetry: AppTelemetry
            ) -> AbstractAsyncContextManager[changes_runtime.Runtime]:
                return changes_runtime.open_runtime(
                    settings,
                    changes_backends(store),
                    model=chat_model(settings, timeout=120),
                    embeddings=KeywordEmbeddings(),
                    mcp_targets=changes_servers.server_targets(settings, proxy.url),
                    telemetry=telemetry,
                    context_analysis=OFFLINE_ANALYSIS,
                )

            async with compose(
                settings,
                compliance=audits,
                changes=investigations,
                events=EventLog(),
                metrics=InMemoryMetricReader(),
            ) as started:
                yield started

    try:
        with TestClient(create_app(runtime)) as started:
            yield started
    finally:
        store.close()


def test_health_reports_a_configured_model(client: TestClient) -> None:
    health = client.get("/api/health").json()

    assert health["status"] == "ok"
    assert health["model_configured"] is True
    assert set(health["compliance"]["mcp_servers"]) == {
        compliance_servers.FILESYSTEM,
        compliance_servers.EVERYTHING,
        compliance_servers.PLAYWRIGHT,
    }
    assert set(health["changes"]["mcp_servers"]) == {
        changes_servers.FILESYSTEM,
        changes_servers.EVERYTHING,
        changes_servers.PLAYWRIGHT,
    }


def test_audit_of_the_target_page_is_grounded_and_recorded(
    client: TestClient, target_site: str
) -> None:
    response = client.post(
        "/api/compliance/audits",
        json={"url": f"{target_site}/compliance/"},
        headers=AUDITOR,
    )
    assert response.status_code == 200, response.text
    audit = response.json()

    assert set(audit["mcp_checks"].values()) == {"verified"}
    assert set(audit["mcp_checks"]) == {
        "filesystem",
        "everything",
        "resource",
        "prompt",
        "playwright",
    }
    assert audit["report"]["verdict"] in {"pass", "fail", "needs_review"}
    assert audit["evidence"]
    cited = {finding["policy_id"] for finding in audit["report"]["findings"]}
    assert cited <= {item["policy_id"] for item in audit["evidence"]}
    record = audit["record"]
    if record["status"] == "awaiting_approval":
        decided = client.post(
            f"/api/compliance/audits/{audit['audit_id']}/approval",
            json={"approve": True},
            headers=OFFICER,
        )
        record = decided.json()["record"]
    assert record["status"] == "recorded"
    feedback = client.post(
        f"/api/compliance/audits/{audit['audit_id']}/feedback",
        json={"rating": "up", "correction": None},
        headers=AUDITOR,
    )
    assert feedback.status_code == 200, feedback.text


def test_investigation_cites_the_workspace_and_awaits_a_go_decision(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/changes/investigate",
        json={"question": "Is release 301 ready to deploy?"},
        headers=INVESTIGATOR,
    )
    assert response.status_code == 200, response.text
    investigation = response.json()

    assert set(investigation["mcp_checks"].values()) == {"verified"}
    assert "playwright" in investigation["mcp_checks"]
    report = investigation["report"]
    assert report["decision"] in {"go", "no_go"}
    assert report["evidence"]
    decision = investigation["release_decision"]
    if decision["status"] == "awaiting_approval":
        decided = client.post(
            f"/api/changes/investigations/{investigation['investigation_id']}/approval",
            json={"approve": False},
            headers=MANAGER,
        )
        decision = decided.json()["release_decision"]
        assert decision["status"] == "rejected"
    else:
        assert decision["status"] == "recorded"
    feedback = client.post(
        f"/api/changes/investigations/{investigation['investigation_id']}/feedback",
        json={"rating": "up"},
        headers=INVESTIGATOR,
    )
    assert feedback.status_code == 200, feedback.text
