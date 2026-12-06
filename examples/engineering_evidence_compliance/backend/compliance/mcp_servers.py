"""The MCP servers the compliance auditor registers on its `MCPRuntime`."""

from __future__ import annotations

from typing import Any

from ..mcp_launch import ServerKind, browser_arguments, stdio_server
from ..settings import Settings

FILESYSTEM = "compliance-filesystem"
EVERYTHING = "compliance-everything"
PLAYWRIGHT = "compliance-playwright"


def server_targets(settings: Settings) -> dict[str, dict[str, Any]]:
    """Return the FastMCP configuration of every server, keyed by server ID."""
    browser = browser_arguments(settings, settings.browser_output_dir / "compliance")
    return {
        PLAYWRIGHT: stdio_server(settings, PLAYWRIGHT, ServerKind.PLAYWRIGHT, browser),
        FILESYSTEM: stdio_server(
            settings,
            FILESYSTEM,
            ServerKind.FILESYSTEM,
            [str(settings.compliance_workspace)],
        ),
        EVERYTHING: stdio_server(
            settings, EVERYTHING, ServerKind.EVERYTHING, ["stdio"]
        ),
    }
