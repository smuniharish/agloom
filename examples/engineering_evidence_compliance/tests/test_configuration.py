"""Shared configuration and the launch of the stdio MCP servers."""

from __future__ import annotations

from pathlib import Path

import pytest
from backend.mcp_launch import PACKAGES, ServerKind, browser_arguments, stdio_server
from backend.settings import ROOT, Settings, SettingsError

BASE = {"DATABASE_URL": "postgresql://db.invalid/evidence"}


def settings(**overrides: str) -> Settings:
    return Settings.from_environment({**BASE, **overrides})


def test_defaults_are_safe_for_local_development() -> None:
    configured = settings()

    assert configured.target_site_url == "http://target-site/changes"
    assert configured.mcp_launcher == "npx"
    assert configured.browser_sandbox is True
    assert configured.observability_enabled is False
    assert configured.policies_file == ROOT / "data" / "policies.json"
    assert configured.compliance_workspace == ROOT / "workspace" / "compliance"
    assert configured.changes_workspace == ROOT / "workspace" / "changes"


@pytest.mark.parametrize(
    ("environment", "message"),
    [
        ({"DATABASE_URL": ""}, "DATABASE_URL is required"),
        ({"DATABASE_URL": " "}, "DATABASE_URL is required"),
        ({"MCP_SERVER_LAUNCHER": "docker"}, "MCP_SERVER_LAUNCHER"),
        ({"TARGET_SITE_URL": "file:///etc/passwd"}, "TARGET_SITE_URL"),
        ({"BROWSER_SANDBOX": "sometimes"}, "BROWSER_SANDBOX must be a boolean"),
        ({"METRICS_ENABLED": "maybe"}, "METRICS_ENABLED must be a boolean"),
        ({"AUDIT_TIMEOUT_SECONDS": "soon"}, "must be a number"),
        ({"INVESTIGATION_TIMEOUT_SECONDS": "-1"}, "must be positive"),
        ({"APPROVAL_TTL_SECONDS": "0"}, "must be positive"),
    ],
)
def test_invalid_configuration_is_rejected(
    environment: dict[str, str], message: str
) -> None:
    with pytest.raises(SettingsError, match=message):
        Settings.from_environment({**BASE, **environment})


def test_the_target_site_url_drops_its_trailing_slash() -> None:
    assert settings(TARGET_SITE_URL="http://site/x/").target_site_url == "http://site/x"


@pytest.mark.parametrize("kind", list(ServerKind))
def test_npx_launches_the_pinned_package_version(kind: ServerKind) -> None:
    package, version, _ = PACKAGES[kind]
    target = stdio_server(settings(), "server", kind, ["arg"])

    server = target["mcpServers"]["server"]
    assert Path(server["command"]).stem.casefold() == "npx"
    assert server["args"] == ["-y", f"{package}@{version}", "arg"]
    assert server["keep_alive"] is False


@pytest.mark.parametrize("kind", list(ServerKind))
def test_installed_servers_run_without_downloads(kind: ServerKind) -> None:
    configured = settings(MCP_SERVER_LAUNCHER="installed")
    target = stdio_server(configured, "server", kind, ["arg"])

    server = target["mcpServers"]["server"]
    assert Path(server["command"]).stem == PACKAGES[kind][2]
    assert server["args"] == ["arg"]
    assert server["keep_alive"] is False


def test_browser_is_headless_isolated_and_writes_only_to_its_output_dir(
    tmp_path: Path,
) -> None:
    arguments = browser_arguments(
        settings(BROWSER_EXECUTABLE="/usr/local/bin/chromium", BROWSER_SANDBOX="false"),
        tmp_path,
    )

    assert arguments[:5] == [
        "--headless",
        "--isolated",
        "--no-webmcp",
        "--image-responses",
        "omit",
    ]
    assert arguments[arguments.index("--output-dir") + 1] == str(tmp_path)
    assert arguments[arguments.index("--executable-path") + 1] == (
        "/usr/local/bin/chromium"
    )
    assert arguments[-1] == "--no-sandbox"


def test_a_browser_channel_selects_an_installed_browser(tmp_path: Path) -> None:
    arguments = browser_arguments(settings(BROWSER_CHANNEL="msedge"), tmp_path)

    assert arguments[arguments.index("--browser") + 1] == "msedge"
    assert "--executable-path" not in arguments
    assert "--no-sandbox" not in arguments
