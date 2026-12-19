# Integrations

Agloom uses LangChain and LangGraph as its underlying runtime and keeps their
standard extension points, so the models, tools, middleware, and checkpointers
you already use work unchanged. This page summarizes what that means in
practice and links to the pages for each integration.

## LangChain

| What | How Agloom uses it |
|---|---|
| Agents are runnables | An agent is a LangChain `Runnable`: `invoke`, `ainvoke`, `stream`, `astream`, and use inside LCEL chains ([Stream output](../guides/streaming.md#stream-inside-lcel-compositions)) |
| Chat models | Any LangChain `BaseChatModel`. Automatic selection and the routing topologies need a model with structured-output support ([Installation](../getting-started/installation.md#model-requirements)) |
| Tools | LangChain tools or annotated functions in `AgentConfig(tools=[...])` ([Tools and capabilities](../concepts/capabilities.md)) |
| Middleware | LangChain `AgentMiddleware` in `AgentConfig(middleware=[...])`, applied to every tool-capable agent in every topology ([LangChain middleware](middleware.md)) |
| Callbacks | Observers can contribute LangChain callback handlers, as `LangfuseObserver` does ([Observability](../concepts/observability.md)) |

## LangGraph

| What | How Agloom uses it |
|---|---|
| Checkpointers | Any LangGraph checkpointer in `CheckpointConfig(checkpointer=..., authorizer=...)` for durable pauses, resume, and memory; SQLite and PostgreSQL are the validated storage backends ([Memory and checkpoints](../concepts/memory.md)) |
| Interrupts | Approvals, breakpoints (`interrupt_before`/`interrupt_after`), and loop pauses are LangGraph pauses on a checkpointed thread; continue with `agent.resume(ResumeRequest(config=config, value=value))` ([Human-in-the-loop and resume](../guides/human-in-the-loop.md)) |
| Streaming | LangGraph stream modes: `messages` for tokens, `custom` for Agloom events, `updates` for loop progress ([Stream output](../guides/streaming.md)) |
| Composition | Call an agent from a node of your own `StateGraph`; with the enclosing graph's checkpointer, its pauses surface as your graph's interrupts ([Agents inside another graph](../guides/human-in-the-loop.md#agents-inside-another-graph)) |

## Integration pages

<div class="grid cards" markdown>

-   :material-puzzle-outline:{ .lg .middle } __[LangChain middleware](middleware.md)__

    ---

    What middleware wraps, tools contributed by middleware, BehaviorWeave,
    ContextSage, and composing middleware.

-   :material-server-network:{ .lg .middle } __[MCP](mcp.md)__

    ---

    MCP tools, resources, and prompts from servers registered with
    mcp-capability-router.

-   :material-swap-horizontal:{ .lg .middle } __[A2A](a2a.md)__

    ---

    Serve an agent over A2A with authentication, and call remote agents as a
    policy-governed tool.

-   :material-chart-line:{ .lg .middle } __[OpenTelemetry and Langfuse](observability.md)__

    ---

    Traces and metrics over OTLP, Prometheus, Grafana, Langfuse, and the
    example stack.

-   :material-package-variant:{ .lg .middle } __[Ecosystem packages](ecosystem.md)__

    ---

    Skills, clarifying questions, admission control, parsed tool output,
    retrieval-ranked tool selection, and sandboxed commands.

-   :material-robot-outline:{ .lg .middle } __[Coding agent skills](agent-skills/index.md)__

    ---

    Agent Skills that teach coding agents to build with and extend Agloom.

</div>

| Integration | Role | How it plugs in |
| --- | --- | --- |
| [agentbarrier](https://pypi.org/project/agentbarrier/) | Tool-call policies, approvals, idempotent actions | `policy=` ([Policies and approvals](../concepts/policies.md)) |
| [mcp-capability-router](https://pypi.org/project/mcp-capability-router/) | MCP tools, resources, and prompts | `CapabilityConfig(mcp=...)` ([MCP](mcp.md)) |
| [a2a-sdk](https://pypi.org/project/a2a-sdk/) | Agent-to-agent messages and task lifecycle | `create_a2a_handler`, `a2a_send_message_tool` ([A2A](a2a.md)) |
| LangChain middleware | Behavior around model and tool calls | `middleware=` ([LangChain middleware](middleware.md)) |
| LangGraph checkpointers | Durable pauses, resume, and memory | `CheckpointConfig(checkpointer=...)` ([Memory and checkpoints](../concepts/memory.md)) |
| OpenTelemetry, Prometheus, Langfuse | Traces, metrics, and structured logs | `ObservabilityConfig(observers=...)` ([OpenTelemetry and Langfuse](observability.md)) |

The ecosystem packages and OpenTelemetry are core dependencies. The optional
extras add backends: `postgres` (PostgreSQL checkpointer and policy store),
`sqlite` (SQLite checkpointer), and `langfuse` (the Langfuse observer). See
[Installation](../getting-started/installation.md#optional-extras).

The API reference for these integrations is on the
[Integrations](../api/integrations.md) and [A2A](../api/a2a.md) pages.
