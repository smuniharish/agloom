# Agent

Create agents with [`create_agent`](#agloom.create_agent) and one
[`AgentConfig`](#agloom.AgentConfig). The returned
[`Agent`](#agloom.Agent) is a LangChain `Runnable`: use it anywhere a runnable is
accepted, including as a node or sub-agent of another graph; see
[Agents inside another graph](../guide/how-to/human-in-the-loop.md#agents-inside-another-graph)
for pausing there.

See the [configuration guide](../getting-started/configuration.md) for a walkthrough of
every field.

::: agloom.create_agent

::: agloom.Agent
    options:
      merge_init_into_class: false

::: agloom.BREAKPOINT_INTERRUPT

The `type` of the interrupt reported when a run stops at a
`CheckpointConfig.interrupt_before` or `interrupt_after` node. Its payload lists the configured
`interrupt_before` and `interrupt_after` node names. Continue the thread with
[`Agent.resume`](#agloom.Agent.resume). See
[Human-in-the-loop and resume](../guide/how-to/human-in-the-loop.md).

## Configuration

`AgentConfig` and its sections are frozen Pydantic models that reject unknown
fields. Declarative contradictions raise Pydantic's `ValidationError` when the
configuration is built; `create_agent` raises
[`ConfigurationError`](errors.md#agloom.ConfigurationError) for tool and policy problems.

::: agloom.AgentConfig

::: agloom.TopologyConfig

::: agloom.CapabilityConfig

::: agloom.CheckpointConfig

::: agloom.LoopConfig

::: agloom.ObservabilityConfig
