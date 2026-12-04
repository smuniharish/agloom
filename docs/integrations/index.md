# Integrations

Agloom builds on LangChain and LangGraph and plugs ecosystem behavior in
through their standard extension points. There are no Agloom-specific
adapters to learn: middleware is LangChain `AgentMiddleware`, checkpointers
are LangGraph checkpointers, and tools are LangChain tools.

<div class="grid cards" markdown>

-   :material-puzzle-outline:{ .lg .middle } __[LangChain middleware](middleware.md)__

    ---

    The middleware stack around every model and tool call, tools contributed
    by middleware, BehaviorWeave, ContextSage, and LangChain middleware,
    applied to every tool-capable agent in every topology.

-   :material-package-variant:{ .lg .middle } __[Ecosystem packages](ecosystem.md)__

    ---

    A2A, skills, clarifying questions, admission control, parsed tool output,
    retrieval-ranked tool selection, and sandboxed commands, each one
    argument away.

</div>

| Integration | Role | How it plugs in |
| --- | --- | --- |
| [agentbarrier](https://pypi.org/project/agentbarrier/) | Tool-call policies, approvals, exactly-once actions | `policy=` ([Policies and approvals](../guide/concepts/policies.md)) |
| [mcp-capability-router](https://pypi.org/project/mcp-capability-router/) | MCP tools, resources, and prompts | `CapabilityConfig(mcp=...)` ([Capabilities and MCP](../guide/concepts/capabilities.md)) |
| [a2a-sdk](https://pypi.org/project/a2a-sdk/) | Agent-to-agent messages and task lifecycle | `create_a2a_handler`, `a2a_send_message_tool` ([Agent-to-agent communication](../guide/concepts/a2a.md)) |
| LangChain middleware | Behavior around every model and tool call | `middleware=` ([LangChain middleware](middleware.md)) |
| LangGraph checkpointers | Durable pauses, resume, and memory | `CheckpointConfig(checkpointer=...)` ([Human-in-the-loop and resume](../guide/how-to/human-in-the-loop.md)) |
| OpenTelemetry, Prometheus, Langfuse | Traces, metrics, and structured logs | `ObservabilityConfig(observers=...)` ([Observability](../guide/concepts/observability.md)) |

The ecosystem packages are core dependencies. The optional extras add
backends: `postgres` (PostgreSQL checkpointer and policy store), `sqlite`
(SQLite checkpointer), `opentelemetry` (OpenTelemetry SDK and OTLP exporter),
and `langfuse` (the Langfuse observer). See [Installation](../getting-started/installation.md#optional-extras).

The API reference for these integrations is on the
[Integrations](../api/integrations.md) and [A2A](../api/a2a.md) pages.
