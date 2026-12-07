"""Launch configuration of the stdio MCP servers both feature areas register.

Locally the servers are started with `npx` at the pinned versions; container
images install the same versions and set `MCP_SERVER_LAUNCHER=installed` to
run them without downloads.
"""

from __future__ import annotations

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


def browser_arguments(
    settings: Settings, output_dir: Path, proxy_url: str
) -> list[str]:
    """Return the Playwright MCP arguments: headless, isolated, and read-mostly.

    Visited pages are untrusted, so tools that a page registers through WebMCP
    and image responses are disabled, and output files go to `output_dir`
    instead of the working directory. Every browser request, loopback
    included, goes through the egress proxy at `proxy_url`, which enforces
    the outbound URL policy on navigations, redirects, and subresources.
    """
    arguments = [
        "--headless",
        "--isolated",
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
