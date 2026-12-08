"""Shared configuration and the launch of the stdio MCP servers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from backend.mcp_launch import PACKAGES, ServerKind, browser_arguments, stdio_server
from backend.settings import ROOT, Settings, SettingsError

BASE = {"DATABASE_URL": "postgresql://db.invalid/evidence"}
PROXY = "http://127.0.0.1:3128"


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
        ({"TARGET_SITE_URL": "http://user@target-site/"}, "credentials"),
        ({"TARGET_SITE_URL": "http://target-site:8080/"}, "Port 8080"),
        ({"EGRESS_ALLOWED_PORTS": "80,http"}, "EGRESS_ALLOWED_PORTS"),
        ({"EGRESS_ALLOWED_PORTS": "70000"}, "EGRESS_ALLOWED_PORTS"),
        ({"EGRESS_INTERNAL_HOSTS": "target-site:x"}, "EGRESS_INTERNAL_HOSTS"),
        ({"EGRESS_INTERNAL_HOSTS": "169.254.169.254"}, "EGRESS_INTERNAL_HOSTS"),
        ({"EGRESS_INTERNAL_HOSTS": "[fd00:ec2::254]:80"}, "EGRESS_INTERNAL_HOSTS"),
        ({"EGRESS_MAX_REDIRECTS": "0"}, "must be positive"),
        ({"API_PRINCIPALS": "{}"}, "JSON list"),
        ({"API_PRINCIPALS": '[{"subject": "a", "roles": ["auditor"]}]'}, "SHA-256"),
        (
            {
                "API_PRINCIPALS": '[{"subject": "a", "roles": ["root"], '
                f'"token_sha256": "{"0" * 64}"}}]'
            },
            "unknown role",
        ),
        (
            {
                "API_PRINCIPALS": (
                    f'[{{"subject": "a", "roles": ["auditor"], "token_sha256": '
                    f'"{"0" * 64}"}}, {{"subject": "b", "roles": ["auditor"], '
                    f'"token_sha256": "{"0" * 64}"}}]'
                )
            },
            "repeats",
        ),
    ],
)
def test_invalid_configuration_is_rejected(
    environment: dict[str, str], message: str
) -> None:
    with pytest.raises(SettingsError, match=message):
        Settings.from_environment({**BASE, **environment})


def test_internal_hosts_may_use_their_own_port() -> None:
    configured = settings(
        TARGET_SITE_URL="http://127.0.0.1:8080/changes",
        EGRESS_INTERNAL_HOSTS="127.0.0.1:8080, target-site",
        EGRESS_ALLOWED_PORTS="443",
    )

    assert configured.egress_internal_hosts == ("127.0.0.1:8080", "target-site")
    assert configured.egress_allowed_ports == frozenset({443})
    assert configured.url_policy().endpoint("http://127.0.0.1:8080/").port == 8080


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


def test_browser_is_headless_and_writes_only_to_its_output_dir(
    tmp_path: Path,
) -> None:
    arguments = browser_arguments(
        settings(BROWSER_EXECUTABLE="/usr/local/bin/chromium", BROWSER_SANDBOX="false"),
        tmp_path,
        PROXY,
    )

    assert arguments[0] == "--headless"
    assert "--isolated" not in arguments
    assert arguments[arguments.index("--user-data-dir") + 1] == str(
        tmp_path / "profile"
    )
    assert arguments[arguments.index("--output-dir") + 1] == str(tmp_path)
    assert arguments[arguments.index("--executable-path") + 1] == (
        "/usr/local/bin/chromium"
    )
    assert arguments[arguments.index("--proxy-server") + 1] == PROXY
    assert "--no-webmcp" in arguments
    assert arguments[arguments.index("--image-responses") + 1] == "omit"
    assert arguments[-1] == "--no-sandbox"


def test_browser_webrtc_cannot_bypass_the_egress_proxy(tmp_path: Path) -> None:
    arguments = browser_arguments(settings(), tmp_path, PROXY)

    preferences = tmp_path / "profile" / "Default" / "Preferences"
    assert json.loads(preferences.read_text(encoding="utf-8")) == {
        "webrtc": {"ip_handling_policy": "disable_non_proxied_udp"}
    }
    config = Path(arguments[arguments.index("--config") + 1])
    launch = json.loads(config.read_text(encoding="utf-8"))
    assert launch["browser"]["launchOptions"]["args"] == [
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"
    ]


def test_every_launch_starts_from_a_fresh_profile(tmp_path: Path) -> None:
    browser_arguments(settings(), tmp_path, PROXY)
    leftover = tmp_path / "profile" / "Default" / "Cookies"
    leftover.write_text("session=1", encoding="utf-8")

    browser_arguments(settings(), tmp_path, PROXY)

    assert not leftover.exists()
    assert (tmp_path / "profile" / "Default" / "Preferences").is_file()


def test_a_browser_channel_selects_an_installed_browser(tmp_path: Path) -> None:
    arguments = browser_arguments(settings(BROWSER_CHANNEL="msedge"), tmp_path, PROXY)

    assert arguments[arguments.index("--browser") + 1] == "msedge"
    assert "--executable-path" not in arguments
    assert "--no-sandbox" not in arguments
