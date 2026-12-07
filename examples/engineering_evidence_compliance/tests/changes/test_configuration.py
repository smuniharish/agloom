"""Change investigation MCP server targets and report grounding."""

from __future__ import annotations

from pathlib import Path

from backend.changes.mcp_servers import (
    EVERYTHING,
    FILESYSTEM,
    PLAYWRIGHT,
    server_targets,
)
from backend.changes.models import EvidenceItem, InvestigationReport
from backend.mcp_launch import PACKAGES, ServerKind
from backend.settings import Settings

BASE = {"DATABASE_URL": "postgresql://db.invalid/engineering"}
PROXY = "http://127.0.0.1:3128"


def settings(**overrides: str) -> Settings:
    return Settings.from_environment({**BASE, **overrides})


KINDS = {
    FILESYSTEM: ServerKind.FILESYSTEM,
    EVERYTHING: ServerKind.EVERYTHING,
    PLAYWRIGHT: ServerKind.PLAYWRIGHT,
}


def test_the_investigator_registers_its_own_pinned_servers(tmp_path: Path) -> None:
    configured = settings(
        CHANGES_WORKSPACE_DIR=str(tmp_path / "workspace"),
        BROWSER_OUTPUT_DIR=str(tmp_path / "browser"),
    )
    targets = server_targets(configured, PROXY)

    assert list(targets) == [FILESYSTEM, EVERYTHING, PLAYWRIGHT]
    for server_id, kind in KINDS.items():
        package, version, _ = PACKAGES[kind]
        server = targets[server_id]["mcpServers"][server_id]
        assert Path(server["command"]).stem.casefold() == "npx"
        assert server["args"][:2] == ["-y", f"{package}@{version}"]
        assert server["keep_alive"] is False
    browser = targets[PLAYWRIGHT]["mcpServers"][PLAYWRIGHT]["args"]
    assert targets[FILESYSTEM]["mcpServers"][FILESYSTEM]["args"][-1] == str(
        (tmp_path / "workspace").resolve()
    )
    assert targets[EVERYTHING]["mcpServers"][EVERYTHING]["args"][-1] == "stdio"
    assert browser[browser.index("--output-dir") + 1] == str(
        tmp_path / "browser" / "changes"
    )
    assert browser[browser.index("--proxy-server") + 1] == PROXY


def test_installed_servers_run_without_downloads(tmp_path: Path) -> None:
    configured = settings(
        MCP_SERVER_LAUNCHER="installed", BROWSER_OUTPUT_DIR=str(tmp_path)
    )
    targets = server_targets(configured, PROXY)

    command = targets[PLAYWRIGHT]["mcpServers"][PLAYWRIGHT]["command"]
    assert Path(command).stem == "playwright-mcp"
    assert "-y" not in targets[PLAYWRIGHT]["mcpServers"][PLAYWRIGHT]["args"]
    assert targets[PLAYWRIGHT]["mcpServers"][PLAYWRIGHT]["keep_alive"] is False


def build_report(*citations: str) -> InvestigationReport:
    return InvestigationReport(
        decision="no_go",
        risk="high",
        summary="Not ready.",
        evidence=[
            EvidenceItem(claim="Missing approval.", citation=citation)
            for citation in citations
        ],
        recommendation="Do not deploy.",
    )


def test_grounding_requires_one_allowed_bracketed_id_per_claim() -> None:
    allowed = {"RELEASE-301", "ADR-101"}

    assert build_report("[RELEASE-301]", "[ADR-101]").grounded(allowed)
    assert build_report("[RELEASE-301]").citations() == ["RELEASE-301"]
    assert not build_report("[release]").grounded(allowed)
    assert not build_report("[RELEASE-999]").grounded(allowed)
    assert not build_report("RELEASE-301").grounded(allowed)
    assert not build_report("[RELEASE-301] [ADR-101]").grounded(allowed)
