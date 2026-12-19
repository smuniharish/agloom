# Tools and capabilities

A capability is something an agent or its host can use: a calculator, an
application service, or a tool, resource, or prompt from an MCP server.
Choose whether the model should be able to call it or whether your host
should retain control.

| What to give the agent | Configure with | Who calls it |
| --- | --- | --- |
| Local LangChain tools or annotated functions | `AgentConfig(tools=...)` | The model during a tool-capable run, or your code |
| Tools contributed by middleware | `AgentConfig(middleware=...)` | The model when the tool is available, or your code |
| Application services | `CapabilityConfig(objects=...)` | Your code |
| MCP tools | `CapabilityConfig(mcp=...)` | The model during a tool-capable run, or your code |
| MCP resources and prompts | `CapabilityConfig(mcp=...)` | Your code |

Give each capability a unique name and a useful description. Agloom
discovers the tools and services you register, plus the capabilities exposed
by the configured MCP runtime. For connection setup, names, and asynchronous
use, see [MCP](../integrations/mcp.md).

## Routing

Before a run, routing selects relevant capabilities from those available.
Filter when the context rules out some capabilities; rank when the catalog
is large enough that presenting every tool would be distracting. The default
router can use application-supplied embeddings, a retriever, or a reranker.
Choose [RetrievalLoom](../integrations/ecosystem.md#tool-selection-with-retrievalloom)
if you already use its retrieval engine.

The model can use only tools offered for that request. DIRECT offers none.
During automatic selection, missing capabilities can inform the execution
plan, but the request is not rejected solely because a capability is missing.
See [Execution selection](execution-selection.md).

!!! note "Routing is not authorization"

    Use [policy](policies.md) to decide whether a specific call may run,
    based on its arguments and the application context. A capability filter
    is not a substitute for checking permissions or isolating tenants.

## Inspecting and executing capabilities

Use `route_capabilities(CapabilityRouteRequest(task=task))` or `aroute_capabilities(CapabilityRouteRequest(task=task))` to inspect the
selection. Use `execute_capability(CapabilityExecutionRequest(name=name, input=input))` or
`aexecute_capability(CapabilityExecutionRequest(name=name, input=input))` to run a capability from your code without
asking the model. Use the async methods for MCP. The async executor runs
synchronous application services in a worker thread, so set deadlines in
the service itself if work must stop when the caller cancels. If you configure
a policy, Agloom validates tool arguments before applying it, including on
direct calls. An unknown name or an invalid argument to a governed tool
raises `CapabilityResolutionError`.

For a custom catalog or selection strategy, supply a
[`CapabilityRegistry`](../api/capabilities.md#agloom.CapabilityRegistry) or a
[`CapabilityRouter`](../api/capabilities.md#agloom.CapabilityRouter). A tool
registered through a custom registry must have the same name as its
descriptor and is subject to the same budgets and policy as a local tool.

Try the [capability routing and extension examples](../examples/index.md#policies-capabilities-and-composition)
for direct execution and a custom registry/router.
