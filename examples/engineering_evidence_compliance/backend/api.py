"""Response bodies both feature areas' routers share."""

from __future__ import annotations

from typing import Any

from agentbarrier.runtime import RuntimePolicy
from mcp_capability_router import MCPRuntime, ServerRequest
from refresh_engine import RefreshResult


async def capabilities(mcp: MCPRuntime) -> dict[str, Any]:
    """Return the health of every MCP server and the capabilities they expose."""
    records = await mcp.registry.list()
    return {
        "servers": {
            server: str(await mcp.health(ServerRequest(server_id=server)))
            for server in mcp.servers
        },
        "capabilities": [
            {
                "id": record.capability_id,
                "server": record.server_id,
                "type": str(record.type),
                "name": record.name,
            }
            for record in records
        ],
    }


def governance(policy: RuntimePolicy, consequential: dict[str, str]) -> dict[str, Any]:
    """Return the runtime policy, its consequential tools, and every rule."""
    return {
        "policy_version": policy.version,
        "default_effect": policy.default_effect.value,
        "consequential": consequential,
        "rules": [
            {
                "name": rule.name,
                "effect": rule.effect.value,
                "tool": rule.tool,
                "conditions": [
                    {
                        "path": condition.path,
                        "operator": condition.operator.value,
                        "value": condition.value,
                    }
                    for condition in rule.conditions
                ],
            }
            for rule in policy.rules
        ],
    }


def refresh_summary(result: RefreshResult) -> dict[str, Any]:
    """Return the counts of one index refresh."""
    return {
        "status": str(result.status),
        "discovered": result.discovered_count,
        "added": result.added_count,
        "modified": result.modified_count,
        "deleted": result.deleted_count,
        "refreshed": result.refreshed_count,
    }
