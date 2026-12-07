"""Launch configuration of the stdio MCP servers both feature areas register.

Locally the servers are started with `npx` at the pinned versions; container
images install the same versions and set `MCP_SERVER_LAUNCHER=installed` to
run them without downloads.
"""

from __future__ import annotations

import json
import shutil
from enum import StrEnum
from pathlib import Path
from typing import Any

from .settings import Settings


class ServerKind(StrEnum):
    """The MCP server packages the application runs."""

    FILESYSTEM = "filesystem"
    EVERYTHING = "everything"
    PLAYWRIGHT = "playwright"


# server kind -> (npm package, pinned version, installed executable)
PACKAGES: dict[ServerKind, tuple[str, str, str]] = {
    ServerKind.FILESYSTEM: (
        "@modelcontextprotocol/server-filesystem",
        "2026.8.31",
        "mcp-server-filesystem",
    ),
    ServerKind.EVERYTHING: (
        "@modelcontextprotocol/server-everything",
        "2026.8.31",
        "mcp-server-everything",
    ),
    ServerKind.PLAYWRIGHT: ("@playwright/mcp", "0.0.83", "playwright-mcp"),
}


# WebRTC may only use connections that go through the proxy, so it cannot send
# UDP around the egress policy. Chrome and Edge read the profile preference;
# Chromium's headless shell reads only the switch.
WEBRTC_POLICY = "disable_non_proxied_udp"
WEBRTC_SWITCH = f"--force-webrtc-ip-handling-policy={WEBRTC_POLICY}"


def prepare_browser_profile(output_dir: Path) -> tuple[Path, Path]:
    """Create a fresh browser profile and launch configuration in `output_dir`.

    Any profile left by an earlier run is removed, so every server start begins
    without cookies or storage. Returns the profile directory and the Playwright
    MCP configuration file that adds the WebRTC switch to the browser.
    """
    profile = output_dir / "profile"
    shutil.rmtree(profile, ignore_errors=True)
    (profile / "Default").mkdir(parents=True)
    preferences = {"webrtc": {"ip_handling_policy": WEBRTC_POLICY}}
    (profile / "Default" / "Preferences").write_text(
        json.dumps(preferences), encoding="utf-8"
    )
    config = output_dir / "browser-config.json"
    launch = {"browser": {"launchOptions": {"args": [WEBRTC_SWITCH]}}}
    config.write_text(json.dumps(launch), encoding="utf-8")
    return profile, config


def browser_arguments(
    settings: Settings, output_dir: Path, proxy_url: str
) -> list[str]:
    """Return the Playwright MCP arguments: headless, fresh profile, read-mostly.

    Visited pages are untrusted, so tools that a page registers through WebMCP
    and image responses are disabled, and output files go to `output_dir`
    instead of the working directory. Every browser request, loopback
    included, goes through the egress proxy at `proxy_url`, which enforces
    the outbound URL policy on navigations, redirects, and subresources.
    WebRTC is restricted to proxied connections, so it cannot bypass the proxy
    over UDP. The profile is recreated on every call; see
    `prepare_browser_profile`.
    """
    profile, config = prepare_browser_profile(output_dir)
    arguments = [
        "--headless",
        "--user-data-dir",
        str(profile),
        "--config",
        str(config),
        "--no-webmcp",
        "--image-responses",
        "omit",
        "--output-dir",
        str(output_dir),
        "--proxy-server",
        proxy_url,
    ]
    if settings.browser_executable:
        arguments += ["--executable-path", settings.browser_executable]
    elif settings.browser_channel:
        arguments += ["--browser", settings.browser_channel]
    if not settings.browser_sandbox:
        arguments.append("--no-sandbox")
    return arguments


def stdio_server(
    settings: Settings, server_id: str, kind: ServerKind, arguments: list[str]
) -> dict[str, Any]:
    """Return the FastMCP configuration that runs one server over stdio."""
    package, version, executable = PACKAGES[kind]
    if settings.mcp_launcher == "installed":
        command, args = shutil.which(executable) or executable, arguments
    else:
        command = shutil.which("npx") or "npx"
        args = ["-y", f"{package}@{version}", *arguments]
    # The session stays open while the runtime runs; keep_alive=False stops the
    # server process when MCPRuntime.close() ends that session.
    server = {"command": command, "args": args, "keep_alive": False}
    return {"mcpServers": {server_id: server}}
