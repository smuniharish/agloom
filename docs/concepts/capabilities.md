# Tools and capabilities

A capability is anything an agent can use: a LangChain tool, an application
service, or a tool, resource, or prompt exposed by an MCP server. Agloom keeps
all of them in one catalog and routes the relevant subset to each request, so
task analysis, the model, and the policy all work from the same, focused
inventory. This page explains the catalog, how routing filters and ranks it,
and how your code inspects and executes capabilities.

![Capability routing](../assets/diagrams/capability-routing-light.png#only-light)
![Capability routing](../assets/diagrams/capability-routing-dark.png#only-dark)

## The catalog

| Source | Configured with | Kind | Provider | The model can call it |
|---|---|---|---|---|
| LangChain tools and annotated functions | `tools=[...]` | `tool` | `langchain` | Yes |
| Tools contributed by middleware | `middleware=[...]` | `tool` | `middleware` | Yes |
| Application services | `CapabilityConfig(objects={"name": service})` | `application` | `application` | No; call it from code |
| MCP tools | `CapabilityConfig(mcp=runtime)` | `mcp` | `mcp-capability-router` | Yes |
| MCP resources and prompts | `CapabilityConfig(mcp=runtime)` | `mcp` | `mcp-capability-router` | No; read or render from code |

Each entry is a [`CapabilityDescriptor`](../api/capabilities.md#agloom.CapabilityDescriptor)
with a unique name, a description used for routing and analysis, its
[`CapabilityKind`](../api/capabilities.md#agloom.CapabilityKind), its
provider, and the implementing object. Tool names must be unique across
`tools=` and middleware.

### Local tools

Pass LangChain tools, or plain functions with type annotations and a
docstring, in `AgentConfig(tools=[...])`. Tools that LangChain middleware
contributes through `AgentMiddleware.tools`, such as `write_todos` from
`TodoListMiddleware`, are registered the same way. Both are routed, shown to
task analysis, and governed by the policy; see
[LangChain middleware](../integrations/middleware.md#tools-contributed-by-middleware).

### Application capabilities

An application capability is a service your code calls, not the model: any
object with a `description` and an `invoke` method, or a plain callable. It
takes part in routing and task analysis, and your code executes it through the
agent so that the policy still applies:

```python
from agloom import AgentConfig, CapabilityConfig, create_agent


class PolicyStore:
    description = "Support policies for returns, refunds, and damaged goods."

    def invoke(self, request: dict) -> dict:
        return {
            "topic": request["topic"],
            "policy": "Damaged goods are refunded in full.",
        }


agent = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        capabilities=CapabilityConfig(objects={"policy_store": PolicyStore()}),
    )
)
print(agent.route_capabilities("Find the refund policy for damaged goods.").names)
print(agent.execute_capability("policy_store", {"topic": "damaged goods"}))
```

To use your own catalog implementation or pre-registered descriptors, pass a
[`CapabilityRegistry`](../api/capabilities.md#agloom.CapabilityRegistry) as
`CapabilityConfig(registry=...)`; Agloom registers the agent's tools,
middleware tools, and application capabilities into it. The default is an
[`InMemoryCapabilityRegistry`](../api/capabilities.md#agloom.InMemoryCapabilityRegistry).

A `CapabilityKind.TOOL` descriptor that exists only in your registry,
including one registered after the agent was created, is offered to the model
when routing selects it. It runs through the same routing, budget, and policy
middleware as a tool passed in `tools`. Its `value` must be a LangChain tool
whose name equals the descriptor name; anything else fails with
`ConfigurationError` when the descriptor is selected. With a policy, tool
descriptors the policy hides are left out of routing, so they are never
advertised.

## MCP servers

MCP tools, resources, and prompts join the same catalog when you pass an
application-owned `mcp_capability_router.MCPRuntime` as
`CapabilityConfig(mcp=runtime)`. The catalog is read on every request, so
capabilities that the runtime refreshes are picked up without recreating the
agent. MCP tools are named `<server_id>__<tool>`; resources and prompts are
named `mcp:<capability_id>`. Agents with an MCP runtime run asynchronously.
Server registration, naming rules, and stdio servers are covered in
[MCP](../integrations/mcp.md).

## Routing

Each request is routed before analysis and execution by a
[`CapabilityRouter`](../api/capabilities.md#agloom.CapabilityRouter). The
default is [`DefaultCapabilityRouter`](../api/capabilities.md#agloom.DefaultCapabilityRouter):

1. **Filter.** A [`CapabilityFilter`](../api/capabilities.md#agloom.CapabilityFilter)
   decides which capabilities may be considered for the task. Rejected
   capabilities are never shown to task analysis or the model. The default,
   [`AllowAllCapabilities`](../api/capabilities.md#agloom.AllowAllCapabilities),
   admits everything.
2. **Select.** Without ranking components, every remaining capability is
   selected. Nothing is silently truncated.
3. **Rank** (optional). Capabilities named in the task (by name or `aliases`
   metadata) come first, then semantic matches from an in-memory vector index
   built with your `embeddings`, then documents from your `retriever` that
   carry `capability_name` metadata. An optional `reranker` (any LangChain
   document compressor) reorders the candidates, and at most `max_results`
   (default 20) are selected.

Filtering is how you scope tools per user or tenant; ranking keeps large
catalogs focused:

```python
from agloom import (
    AgentConfig,
    CapabilityConfig,
    CapabilityFilter,
    DefaultCapabilityRouter,
    create_agent,
)


class TenantCapabilities(CapabilityFilter):
    def __init__(self, allowed: set[str]) -> None:
        self.allowed = allowed

    def allows(self, task, capability) -> bool:
        return capability.name in self.allowed


router = DefaultCapabilityRouter(
    capability_filter=TenantCapabilities({"order_status", "search_docs"}),
    embeddings=embeddings,  # any LangChain Embeddings
    max_results=8,
)
agent = create_agent(
    AgentConfig(model=model, tools=tools, capabilities=CapabilityConfig(router=router))
)
```

For a different ranking strategy, implement `CapabilityRouter` or use
[`RetrievalLoomCapabilityRouter`](../integrations/ecosystem.md#tool-selection-with-retrievalloom),
which ranks the catalog with a retrievalloom engine.

The model sees only the routed tools, and routing is enforced at execution
time: if the model calls one of the agent's tools that was not offered for the
current request, the call is answered with an error tool message (`Tool 'name'
is not available for this request.`) and a `ToolCallDenied` event with reason
`ToolNotOffered`; the tool does not run. DIRECT execution offers no tools.

### When no capability fits

A request is never rejected because a capability is missing. During automatic
selection, task analysis lists the actions the user asked for that no routed
tool can perform. The run proceeds: the execution is told which actions are
unavailable and must not be claimed, so the answer says what cannot be done,
and the `TopologySelected` event reports how many were missing. See
[Execution selection](execution-selection.md).

!!! note "Routing is not authorization"

    A filter decides what the model is **offered** for a task; it is not an
    access-control mechanism. Authorization belongs to the
    [`PolicyManager`](../api/policy.md#agloom.PolicyManager), which decides
    whether a specific call with specific arguments may run, needs approval,
    or must run at most once per business key, including calls your own code makes with
    `execute_capability`. Use both: tools that a policy denies for every call
    are also hidden from the model. See [Policies and approvals](policies.md).

## Inspecting and executing capabilities

| Method | Returns |
|---|---|
| `agent.capabilities` | The [`CapabilityRegistry`](../api/capabilities.md#agloom.CapabilityRegistry) of local tools, middleware tools, and application services |
| `agent.route_capabilities(task)` | A [`CapabilitySelection`](../api/capabilities.md#agloom.CapabilitySelection) (`.names`, `.tool_names`, `.capabilities`) |
| `await agent.aroute_capabilities(task)` | The same, including MCP capabilities |
| `agent.execute_capability(name, input)` | What one local or application capability produces (a tool's output or the service's return value), under the policy |
| `await agent.aexecute_capability(name, input)` | The same, including MCP capabilities: a LangChain `ToolMessage` for an MCP tool, the list of resource contents for a resource, and MCP's `GetPromptResult` for a prompt |

Executing a capability directly goes through the same policy as a model tool
call:

- a tool's arguments are validated against its schema first; invalid ones
  raise [`CapabilityResolutionError`](../api/errors.md#agloom.CapabilityResolutionError);
- denied calls raise [`PolicyViolationError`](../api/errors.md#agloom.PolicyViolationError)
  (agentbarrier's `PolicyDenied` for a consequential capability) and emit
  `ToolCallDenied`;
- consequential capabilities run at most once per business key and replay
  their recorded result.

`CapabilityResolutionError` is also raised when your code executes a
capability that is not registered or cannot be executed.

??? example "examples/45_capability_routing.py"

    ```python
    --8<-- "examples/45_capability_routing.py"
    ```
