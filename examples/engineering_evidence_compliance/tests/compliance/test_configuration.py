"""Compliance MCP server targets, policy sources, and grounding."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from backend.compliance.mcp_servers import (
    EVERYTHING,
    FILESYSTEM,
    PLAYWRIGHT,
    server_targets,
)
from backend.compliance.models import AuditReport, Finding
from backend.compliance.policies import IndexOperation, PolicyFileSource
from backend.mcp_launch import PACKAGES, ServerKind
from backend.settings import Settings
from refresh_engine import PlanAction, RefreshOperationContext, RefreshRequest

from .doubles import MemoryPolicies

BASE = {"DATABASE_URL": "postgresql://db.invalid/compliance"}
PROXY = "http://127.0.0.1:3128"
KINDS = {
    PLAYWRIGHT: ServerKind.PLAYWRIGHT,
    FILESYSTEM: ServerKind.FILESYSTEM,
    EVERYTHING: ServerKind.EVERYTHING,
}


def settings(**overrides: str) -> Settings:
    return Settings.from_environment({**BASE, **overrides})


def test_the_auditor_registers_its_own_pinned_servers(tmp_path: Path) -> None:
    configured = settings(
        COMPLIANCE_WORKSPACE_DIR=str(tmp_path / "policies"),
        BROWSER_OUTPUT_DIR=str(tmp_path / "browser"),
    )
    targets = server_targets(configured, PROXY)

    assert list(targets) == [PLAYWRIGHT, FILESYSTEM, EVERYTHING]
    for server_id, kind in KINDS.items():
        package, version, _ = PACKAGES[kind]
        server = targets[server_id]["mcpServers"][server_id]
        assert server["args"][:2] == ["-y", f"{package}@{version}"]
        assert server["keep_alive"] is False
    filesystem = targets[FILESYSTEM]["mcpServers"][FILESYSTEM]["args"]
    browser = targets[PLAYWRIGHT]["mcpServers"][PLAYWRIGHT]["args"]
    assert filesystem[-1] == str((tmp_path / "policies").resolve())
    assert browser[browser.index("--output-dir") + 1] == str(
        tmp_path / "browser" / "compliance"
    )
    assert browser[browser.index("--proxy-server") + 1] == PROXY
    assert targets[EVERYTHING]["mcpServers"][EVERYTHING]["args"][-1] == "stdio"


def test_installed_servers_run_without_downloads(tmp_path: Path) -> None:
    configured = settings(
        MCP_SERVER_LAUNCHER="installed", BROWSER_OUTPUT_DIR=str(tmp_path)
    )
    targets = server_targets(configured, PROXY)

    server = targets[FILESYSTEM]["mcpServers"][FILESYSTEM]
    assert Path(server["command"]).stem == "mcp-server-filesystem"
    assert server["args"] == [str(configured.compliance_workspace)]
    assert server["keep_alive"] is False


async def test_policy_file_source_versions_policies_by_content(tmp_path: Path) -> None:
    path = tmp_path / "policies.json"
    path.write_text(
        json.dumps([{"id": "P-1", "title": "Labels", "body": "Inputs need labels."}]),
        encoding="utf-8",
    )
    source = PolicyFileSource(path)

    discovery = await source.discover()
    [resource] = [item async for item in discovery.resources]
    snapshot = await source.snapshot(resource)
    path.write_text(
        json.dumps([{"id": "P-1", "title": "Labels", "body": "Changed."}]),
        encoding="utf-8",
    )
    [changed] = [item async for item in (await source.discover()).resources]

    assert discovery.complete is True
    assert snapshot.content == "Inputs need labels."
    assert snapshot.metadata["title"] == "Labels"
    assert changed.version != resource.version


@pytest.mark.parametrize(
    "entries",
    [
        [
            {"id": "P-1", "title": "A", "body": "x"},
            {"id": "P-1", "title": "B", "body": "y"},
        ],
        [{"id": "P-1", "title": "A", "body": " "}],
    ],
)
async def test_invalid_policy_files_fail_discovery(
    tmp_path: Path, entries: list[dict[str, str]]
) -> None:
    path = tmp_path / "policies.json"
    path.write_text(json.dumps(entries), encoding="utf-8")

    with pytest.raises(ValueError, match="policy"):
        await PolicyFileSource(path).discover()


async def test_index_operation_applies_refresh_and_delete_plans(tmp_path: Path) -> None:
    path = tmp_path / "policies.json"
    path.write_text(
        json.dumps([{"id": "P-1", "title": "Labels", "body": "Inputs need labels."}]),
        encoding="utf-8",
    )
    source = PolicyFileSource(path)
    [resource] = [item async for item in (await source.discover()).resources]
    index = MemoryPolicies()
    operation = IndexOperation(index)
    request = RefreshRequest()

    await operation(
        RefreshOperationContext(
            resource=resource,
            snapshot=await source.snapshot(resource),
            action=PlanAction.REFRESH,
            request=request,
        )
    )
    assert index.policies == {"P-1": ("Labels", "Inputs need labels.")}
    await operation(
        RefreshOperationContext(
            resource=resource, snapshot=None, action=PlanAction.DELETE, request=request
        )
    )
    assert index.policies == {}


def test_grounding_requires_retrieved_policy_ids() -> None:
    def build(policy_id: str, evidence: list[str]) -> AuditReport:
        return AuditReport(
            verdict="fail",
            summary="Labels are missing.",
            findings=[
                Finding(
                    policy_id=policy_id,
                    requirement="Labels",
                    status="fail",
                    rationale="No label.",
                    evidence_ids=evidence,
                )
            ],
        )

    allowed = {"WEB-ACCESS-001"}
    assert build("WEB-ACCESS-001", ["WEB-ACCESS-001"]).grounded(allowed)
    assert not build("UNKNOWN-001", ["WEB-ACCESS-001"]).grounded(allowed)
    assert not build("WEB-ACCESS-001", ["UNKNOWN-001"]).grounded(allowed)
