# Core concepts

An Agloom agent is one [`create_agent`](../api/agent.md#agloom.create_agent)
call with an [`AgentConfig`](../api/agent.md#agloom.AgentConfig). The result is a
LangChain `Runnable`: for each request it chooses how to execute, governs every
tool call with a policy, and judges the result against the objective within
explicit bounds. Each page below explains one of these concepts.

![Agloom architecture](../assets/diagrams/architecture-light.png#only-light)
![Agloom architecture](../assets/diagrams/architecture-dark.png#only-dark)

<div class="grid cards" markdown>

-   :material-source-branch: **Execution selection**

    ---

    How a request runs DIRECT or in a topology, and how to pin or constrain
    the choice with `TopologyConfig(pattern=...)`.

    [:octicons-arrow-right-24: Execution selection](execution-selection.md)

-   :material-graph-outline: **Topologies**

    ---

    ReAct, Supervisor, Pipeline, Planner, Reflection, Swarm, Blackboard, and
    Hybrid: what each does, when to use it, and how to configure it.

    [:octicons-arrow-right-24: Topologies](topologies.md)

-   :material-sync: **Loop Engineering**

    ---

    The outer loop that evaluates each result against the objective and
    decides, within a `LoopPolicy`, whether to complete, retry, adapt, or stop.

    [:octicons-arrow-right-24: Loop Engineering](loop-engineering.md)

-   :material-shield-check-outline: **Policies and approvals**

    ---

    Allow, deny, or require approval for every tool call, with exactly-once
    execution and audit receipts for consequential tools.

    [:octicons-arrow-right-24: Policies and approvals](policies.md)

-   :material-transit-connection-variant: **Tools and capabilities**

    ---

    Local tools, application services, and MCP capabilities in one catalog,
    routed per request.

    [:octicons-arrow-right-24: Tools and capabilities](capabilities.md)

-   :material-database-clock-outline: **Memory and checkpoints**

    ---

    Conversation memory per thread, thread authorization, durable pauses,
    resume after a crash, and context management.

    [:octicons-arrow-right-24: Memory and checkpoints](memory.md)

-   :material-gauge: **Limits and recursion**

    ---

    `ExecutionLimits` and `LoopPolicy` budgets that bound recursion, fan-out,
    handoffs, iterations, duration, and tool calls.

    [:octicons-arrow-right-24: Limits and recursion](limits.md)

-   :material-chart-timeline-variant: **Observability**

    ---

    Runtime events turned into logs, OpenTelemetry traces and metrics, and
    Langfuse traces.

    [:octicons-arrow-right-24: Observability](observability.md)

-   :material-alert-circle-outline: **Errors**

    ---

    The `AgloomError` hierarchy, what each error means, and how to react.

    [:octicons-arrow-right-24: Errors](errors.md)

</div>

## Shared properties

- **Built on LangChain and LangGraph.** Topologies are LangGraph graphs, and
  every worker, stage, step, and peer is a tool-capable LangChain agent that
  uses the routed tools and your [middleware](../integrations/middleware.md).
- **Enforced in code.** Policies, limits, and loop budgets are checked by
  Agloom, not requested in prompts. With a policy, any tool call no rule
  allows is denied.
- **Bounded.** Recursion, fan-out, plans, handoffs, iterations, duration, and
  tool calls have validated limits, and every loop ends with a typed
  termination reason.
- **Observable.** Selection, policy outcomes, worker lifecycles, and loop
  decisions are emitted as events.

To call agents over A2A, see [Agent-to-agent communication](../integrations/a2a.md).
For how the layers fit together, see [Architecture](../architecture/index.md).
