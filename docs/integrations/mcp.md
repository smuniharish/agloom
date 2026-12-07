# MCP

Agloom connects to Model Context Protocol (MCP) servers through
[mcp-capability-router](https://pypi.org/project/mcp-capability-router/),
which is built on FastMCP and installed with Agloom. MCP tools, resources, and
prompts join the agent's [capability catalog](../concepts/capabilities.md), so
they are routed, analyzed, and governed by the policy like local tools. This
page covers registering servers, naming, and the operational requirements.

## Connect a server

Your application owns the `MCPRuntime`: it registers servers, manages their
lifecycle, and passes the runtime to the agent with
`CapabilityConfig(mcp=runtime)`.

```python
import asyncio

from fastmcp import FastMCP
from mcp_capability_router import MCPRuntime, RefreshPolicy, RegisterServerRequest

from agloom import AgentConfig, CapabilityConfig, create_agent

inventory = FastMCP("inventory")


@inventory.tool
def stock_level(sku: str) -> int:
    """Return the number of units in stock for a SKU."""
    return {"SKU-1": 12}.get(sku, 0)


async def main() -> None:
    async with MCPRuntime() as runtime:
        await runtime.register(
            RegisterServerRequest(
                server_id="inventory",
                target=inventory,
                refresh=RefreshPolicy(on_register=True),
            )
        )
        agent = create_agent(
            AgentConfig(model=model, capabilities=CapabilityConfig(mcp=runtime))
        )
        answer = await agent.ainvoke("How many units of SKU-1 are in stock?")
        print(answer.content)


asyncio.run(main())
```

!!! warning "Always register servers with a refresh policy"

    `register` does not discover a server's capabilities by itself. Pass
    `refresh=RefreshPolicy(on_register=True)`, or call
    `await runtime.refresh()` after registering; otherwise the agent silently
    sees no MCP tools, resources, or prompts. Add `interval=` or
    `change_events=` to the policy to keep the catalog current. Agloom reads
    the runtime's catalog on every request, so refreshed capabilities are
    picked up without recreating the agent.

## Server targets

`RegisterServerRequest(server_id=..., target=...)` accepts a URL, a script
path, an MCP configuration dictionary, an in-process `FastMCP` server, a
transport, or a `fastmcp.Client`. Your application builds only the
`RegisterServerRequest`; Agloom builds the execution, capability, and prompt
requests that mcp-capability-router 3.x expects.

Register stdio servers with an MCP configuration and set
`"keep_alive": False`; otherwise FastMCP keeps the server processes running
after the runtime closes:

```python
await runtime.register(
    RegisterServerRequest(
        server_id="ops",
        target={
            "mcpServers": {
                "ops": {
                    "command": "python",
                    "args": ["ops_server.py"],
                    "transport": "stdio",
                    "keep_alive": False,
                }
            }
        },
        refresh=RefreshPolicy(on_register=True),
    )
)
```

## Names

| Capability | Name in the catalog | Who calls it |
|---|---|---|
| MCP tool | `<server_id>__<tool>`, for example `inventory__stock_level` | The model, or your code with `aexecute_capability` |
| MCP resource | `mcp:<capability_id>` | Your code with `aexecute_capability` |
| MCP prompt | `mcp:<capability_id>` | Your code with `aexecute_capability` |

Tool names stay exactly `<server_id>__<tool>` when both parts use only
letters, digits, `_`, and `-`, the server id contains no `__` and does not end
with `_`, the tool name does not itself end like a digest (`_` followed by 12
hexadecimal characters), and the name fits in 64 characters. Otherwise
unsupported characters become `_` and a 12-character digest of the original
server id and tool name is appended, for example
`my_server__do_thing_3f1c0a9b2e7d`. The name is deterministic, so it does not
change when other servers are added, and two different tools never share a
name: if two capabilities still map to one name, the request fails with
`ConfigurationError` instead of one replacing the other. An MCP tool whose
name matches a capability already in the registry is rejected the same way.
Use these names in policy rules and capability filters; execution always
reaches the exact original server and tool, whose identities are kept in the
descriptor's `mcp_server_id` and `mcp_capability_id` metadata. MCP
capabilities are also matched by their original name and title when the
router ranks by name.

## Policies for MCP tools

MCP tools are ordinary tools for the
[`PolicyManager`](../api/policy.md#agloom.PolicyManager): write rules
against their catalog names, and declare consequential MCP tools as you would
local ones. See [Policies and approvals](../concepts/policies.md) and
`examples/43_policy_mcp.py`.

## Asynchronous execution

MCP clients are asynchronous. An agent with `CapabilityConfig(mcp=...)` runs
with `ainvoke`, `ainvoke_loop`, `astream`, and `aresume`, and your code uses
`aroute_capabilities` and `aexecute_capability`; the synchronous methods raise
[`ConfigurationError`](../api/errors.md#agloom.ConfigurationError).
`aexecute_capability` returns mcp-capability-router's results unchanged: a
LangChain `ToolMessage` for a tool, the list of resource contents for a
resource, and MCP's `GetPromptResult` for a prompt.

For running MCP servers in production, see
[Production deployment](../guides/production.md).

??? example "examples/13_mcp.py"

    ```python
    --8<-- "examples/13_mcp.py"
    ```
