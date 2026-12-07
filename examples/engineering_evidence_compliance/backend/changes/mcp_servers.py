"""The MCP servers the change investigator registers on its `MCPRuntime`."""

from __future__ import annotations

from typing import Any

from ..mcp_launch import ServerKind, browser_arguments, stdio_server
from ..settings import Settings

FILESYSTEM = "changes-filesystem"
EVERYTHING = "changes-everything"
PLAYWRIGHT = "changes-playwright"


def server_targets(settings: Settings, proxy_url: str) -> dict[str, dict[str, Any]]:
    """Return the FastMCP configuration of every server, keyed by server ID.

    The browser sends all of its traffic through the egress proxy at `proxy_url`.
    """
    browser = browser_arguments(
        settings, settings.browser_output_dir / "changes", proxy_url
    )
    return {
        FILESYSTEM: stdio_server(
            settings,
            FILESYSTEM,
            ServerKind.FILESYSTEM,
            [str(settings.changes_workspace)],
        ),
        EVERYTHING: stdio_server(
            settings, EVERYTHING, ServerKind.EVERYTHING, ["stdio"]
        ),
        PLAYWRIGHT: stdio_server(settings, PLAYWRIGHT, ServerKind.PLAYWRIGHT, browser),
    }
