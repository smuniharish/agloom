---
hide:
  - navigation
---

<div class="agloom-hero" markdown>

# Agloom

<p class="agloom-tagline">Build and operate autonomous agent systems with adaptive
execution and orchestration. Agloom chooses the right execution structure for
every request, checks every tool call against an explicit policy, and keeps
working until the <em>objective</em> is met, within budgets you set.</p>

[Get started](getting-started/quickstart.md){ .md-button .md-button--primary }
[Why Agloom](why-agloom.md){ .md-button }
[Examples](examples/index.md){ .md-button }

</div>

## What is Agloom?

Agloom is a package for the intelligent execution and orchestration of
autonomous AI agents. It provides adaptive execution, orchestration, tool
governance, and operational capabilities for complex agent systems. You
describe an agent in one [`AgentConfig`](api/agent.md#agloom.AgentConfig): a
chat model, your tools, and optional policies, budgets, and integrations.
[`create_agent`](api/agent.md#agloom.create_agent) returns the agent, which is
a standard LangChain `Runnable` and composes with the code you already have.

```python
from agloom import AgentConfig, create_agent

agent = create_agent(AgentConfig(model=model, tools=[lookup_order, refund_order]))
answer = agent.invoke("Order A-1042 arrived damaged. Refund it if it qualifies.")
print(answer.content)
```

For each request, Agloom decides how much structure the work needs. A request
that needs no tools runs DIRECT, as one model call. A request that needs tools,
decomposition, specialists, or review runs in one of eight bounded topologies.
Policies, budgets, checkpoints, and telemetry apply the same way in every case.

![Agloom architecture](assets/diagrams/architecture-light.png#only-light)
![Agloom architecture](assets/diagrams/architecture-dark.png#only-dark)

## Key capabilities

<div class="grid cards" markdown>

-   :material-source-branch: **Adaptive execution**

    ---

    DIRECT, or one of ReAct, Supervisor, Pipeline, Planner, Reflection, Swarm,
    Blackboard, and Hybrid, chosen per request or pinned with
    `TopologyConfig(pattern=...)`.

    [:octicons-arrow-right-24: Execution selection](concepts/execution-selection.md)

-   :material-shield-check-outline: **Tool governance**

    ---

    Allow, deny, or require approval for every tool call. Consequential tools
    run at most once per business key, replay their results, and leave audit
    receipts.

    [:octicons-arrow-right-24: Policies and approvals](concepts/policies.md)

-   :material-sync: **Objective-driven loops**

    ---

    Loop Engineering evaluates the objective, adapts within budgets, and stops
    with a typed reason. One-shot by default, at no extra cost.

    [:octicons-arrow-right-24: Loop Engineering](concepts/loop-engineering.md)

-   :material-transit-connection-variant: **Agent-to-tool interoperability**

    ---

    Local tools, application services, and MCP tools, resources, and prompts
    share one catalog, filtered and ranked for each request.

    [:octicons-arrow-right-24: Tools and capabilities](concepts/capabilities.md)

-   :material-lan-connect: **Agent-to-agent interoperability**

    ---

    Serve agents over A2A with fail-closed authentication, and call remote
    agents through a policy-governed tool.

    [:octicons-arrow-right-24: Agent-to-agent communication](integrations/a2a.md)

-   :material-server-network: **Reliability and operations**

    ---

    Checkpointed resume, human-in-the-loop, conversation memory, streaming,
    cancellation, bounded recursion, structured output, traces, metrics, and
    logs.

    [:octicons-arrow-right-24: Deploy to production](guides/production.md)

</div>

## When to use Agloom

Agloom fits applications that:

- serve varied requests, some of which need real orchestration and many of
  which do not;
- call tools with business consequences that must be allowed, approved, and
  run at most once, with unknown outcomes held for reconciliation;
- run long or multi-step work that must stop for explicit, auditable reasons;
- combine local tools, internal services, MCP servers, and other agents behind
  one consistent runtime.

If you need a single fixed graph with no tools and no side effects, plain
LangGraph may be all you need. Agloom is not a model provider, a hosted
platform, or a sandbox; see [Why Agloom](why-agloom.md#what-agloom-is-not).

## Where to go next

| I want to... | Start here |
|---|---|
| Install Agloom and build a first agent | [Installation](getting-started/installation.md), then the [Quickstart](getting-started/quickstart.md) |
| Understand how Agloom works | [Core concepts](concepts/index.md) and [Architecture](architecture/index.md) |
| Solve a specific task | [Guides](guides/index.md) |
| Connect Agloom to other systems | [Integrations](integrations/index.md) |
| Learn from complete code | [Examples](examples/index.md) |
| Look up a class or function | [API reference](api/index.md) |
