# Ecosystem integrations

Start with the pieces your workflow needs. These integrations are available
with Agloom; configure the components you intend to use. Optional packages
are only needed for [specific backends and extras](../getting-started/installation.md).
Your application owns the engines and clients it creates.

| When you need to... | Use |
| --- | --- |
| Serve an agent or call another agent | [A2A](a2a.md) with the A2A SDK |
| Discover remote tools, resources, or prompts | [MCP](mcp.md) with MCP Capability Router |
| Review, deny, or audit tool actions | [Agentbarrier policies](../concepts/policies.md) |
| Summarize context or apply behavior rules | [ContextSage and BehaviorWeave middleware](middleware.md) |
| Use feedback or refresh stale sources | [Feedback Manager or Refresh Engine](../guides/loops.md) |
| Return a validated object | [Structured output](../guides/structured-output.md) with xstructured |
| Explain model decisions or export telemetry | [agxai explanations](../concepts/observability.md#explainability) or [OpenTelemetry and Langfuse](observability.md) |

## Before and during execution

The [incident triage example](../examples/index.md#integrations-and-runtime)
shows how to combine these options without a live model:

| Integration | What it does |
| --- | --- |
| `SkillsMiddleware` | Selects reviewed instructions from AGSkillManager. Only register trusted instructions: the user's query selects skills but should never become a system instruction. |
| `SufficiencyMiddleware` | Asks for missing information before calling the agent's model or tools. |
| `ResourceAdmissionMiddleware` | Requests a ResourceRa reservation around model calls, tool calls, or both. A rejected model call raises an execution error; a rejected tool call returns a tool error. |
| `ToolOutputParsingMiddleware` | Adds ParseFabric results to tool output as an artifact and an event summary. |

Use the asynchronous agent API for integrations that do asynchronous work.
An unsupported synchronous call raises `ConfigurationError`.

## Tool selection with RetrievalLoom

Configure `CapabilityConfig(router=...)` with a `RetrievalLoomCapabilityRouter`
to rank the tools eligible for a request. If retrieval finds no match, the
router can still offer allowed capabilities up to its configured limit. This
does not replace tool authorization.

Concurrent requests for the same catalog share indexing. If the initial
attempt fails or is cancelled, another request can retry. A partial ingestion
raises `CapabilityError`; the router does not treat the incomplete catalog as
ready.

Open the retrieval engine before using the router and `await router.aclose()`
before closing the engine. Router shutdown rejects new routes, waits for
in-flight operations, and purges only its own collections. Retry shutdown
if cleanup fails or is cancelled. Eviction failures are logged and retried
by later routes or shutdown. Bound or cancel stalled routes in the
application; closing the router does not cancel them.

See the [retrieval and routing example](../examples/index.md#integrations-and-runtime)
for document retrieval alongside capability ranking.

## Sandboxed commands with Isolattice

Use `sandbox_tool` when an agent needs to run a command inside an
application-owned sandbox. Select an appropriate backend, restrict the
commands and network access, and set resource limits. Govern the tool with
the same policy as other consequential actions; sandboxing is not
authorization. The [sandbox example](../examples/index.md#integrations-and-runtime)
requires a rootless Podman connection and runs a fixed command with the
network disabled.
