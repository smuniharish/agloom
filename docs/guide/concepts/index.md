# Concepts

An Agloom agent is one [`create_agent`](../../api/agent.md#agloom.create_agent)
call with an [`AgentConfig`](../../api/agent.md#agloom.AgentConfig) that returns a LangChain `Runnable`. Each concept page answers one
question about what happens when it runs:

| Concept | Question it answers | Configured with |
| --- | --- | --- |
| [Execution selection](execution-selection.md) | How is this request executed: DIRECT or a topology? | `TopologyConfig(pattern=..., strategy=...)` |
| [Topologies](topologies.md) | What graph runs the request, and with which nodes? | `TopologyConfig(pattern=..., workers=..., stages=..., composition=...)` |
| [Capabilities and MCP](capabilities.md) | Which tools, services, and MCP capabilities can this request see? | `tools=`, `CapabilityConfig(mcp=..., router=...)` |
| [Policies and approvals](policies.md) | May this tool call run, does it need a reviewer, and does it run exactly once? | `policy=` |
| [Loop Engineering](loop-engineering.md) | Was the objective met, and what happens next? | `LoopConfig(policy=..., evaluator=...)` |
| [Execution limits and recursion](limits.md) | How much work may one invocation do? | `limits=`, `LoopConfig(policy=...)` |
| [Observability](observability.md) | What did the agent decide, and why? | `ObservabilityConfig(observers=...)` |
| [Agent-to-agent communication](a2a.md) | How do agents call each other over A2A? | `create_a2a_handler`, `a2a_send_message_tool` |
| [Errors](errors.md) | What went wrong, and how should the caller react? | Exceptions derived from `AgloomError` |

![Agloom architecture](../../assets/diagrams/architecture-light.png#only-light)
![Agloom architecture](../../assets/diagrams/architecture-dark.png#only-dark)

## Shared properties

- **Built on LangChain and LangGraph.** Topologies are compiled LangGraph
  graphs, and every worker, stage, step, and peer is a tool-capable LangChain
  agent with the routed tools and your
  [middleware](../../integrations/middleware.md).
- **Enforced in code.** Policies, limits, and loop budgets are checked by
  Agloom, not requested in prompts. Anything no policy rule allows is denied.
- **Bounded.** Recursion, fan-out, plans, handoffs, iterations, duration, and
  tool calls all have validated limits, and every loop stops with a typed
  termination reason.
- **Observable.** Routing, selection, policy outcomes, and loop decisions are
  emitted as events that observers turn into logs, metrics, and traces.

For how these layers fit together, see [Architecture](../../architecture/index.md).
