---
hide:
  - navigation
---

<div class="agloom-hero" markdown>

# Agloom

<p class="agloom-tagline">The agent harness for LangChain and LangGraph. Agloom
chooses the right execution structure for every request, checks every tool call
against an explicit policy, and keeps working until the <em>objective</em> is
met, within budgets you set.</p>

[Get started](getting-started/quickstart.md){ .md-button .md-button--primary }
[Why Agloom](why-agloom.md){ .md-button }
[Examples](examples/index.md){ .md-button }

</div>

## What is Agloom?

Agloom is a Python library. You give it a LangChain chat model, your tools, and
optional policies, budgets, and integrations in one
[`AgentConfig`](api/agent.md#agloom.AgentConfig); [`create_agent`](api/agent.md#agloom.create_agent)
returns an agent that is a standard LangChain `Runnable`.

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

-   :material-source-branch: **Task-aware execution**

    ---

    DIRECT, or one of ReAct, Supervisor, Pipeline, Planner, Reflection, Swarm,
    Blackboard, and Hybrid, chosen per request or pinned with
    `TopologyConfig(pattern=...)`.

    [:octicons-arrow-right-24: Execution selection](concepts/execution-selection.md)

-   :material-shield-check-outline: **Policy-governed tools**

    ---

    Allow, deny, or require approval for every tool call. Consequential tools
    run exactly once per business key and leave audit receipts.

    [:octicons-arrow-right-24: Policies and approvals](concepts/policies.md)

-   :material-sync: **Loop Engineering**

    ---

    An outer loop evaluates the objective, adapts within budgets, and stops
    with a typed reason. One-shot by default, at no extra cost.

    [:octicons-arrow-right-24: Loop Engineering](concepts/loop-engineering.md)

-   :material-transit-connection-variant: **One capability catalog**

    ---

    LangChain tools, application services, and MCP tools, resources, and
    prompts, filtered and ranked for each request.

    [:octicons-arrow-right-24: Tools and capabilities](concepts/capabilities.md)

-   :material-lan-connect: **Integrations**

    ---

    LangChain middleware, MCP, A2A, OpenTelemetry, Langfuse, and the Agloom
    ecosystem packages.

    [:octicons-arrow-right-24: Integrations](integrations/index.md)

-   :material-server-network: **Production runtime**

    ---

    Checkpointed resume, human-in-the-loop, streaming, cancellation, bounded
    recursion, structured output, traces, metrics, and logs.

    [:octicons-arrow-right-24: Deploy to production](guides/production.md)

</div>

## When to use Agloom

Agloom fits applications that:

- serve varied requests, some of which need real orchestration and many of
  which do not;
- call tools with business consequences that must be allowed, approved, and
  executed exactly once;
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
