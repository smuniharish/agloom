---
hide:
  - navigation
---

<div class="agloom-hero" markdown>

# Agloom

<p class="agloom-tagline">Run LangChain agents with a workflow that fits each
request. Set rules for tool calls and use budgets to limit how long agents
work toward an <em>objective</em>.</p>

[Get started](getting-started/quickstart.md){ .md-button .md-button--primary }
[Why Agloom](why-agloom.md){ .md-button }
[Examples](examples/index.md){ .md-button }

</div>

## What is Agloom?

Agloom is a Python library that runs inside your application. Describe an
agent in one [`AgentConfig`](api/agent.md#agloom.AgentConfig): your chat
model and tools, plus any policies, budgets, or integrations you need.
[`create_agent`](api/agent.md#agloom.create_agent) returns the agent, which is
a standard LangChain `Runnable` and composes with the code you already have.

```python
from agloom import AgentConfig, create_agent

agent = create_agent(AgentConfig(model=model, tools=[lookup_order, refund_order]))
answer = agent.invoke("Order A-1042 arrived damaged. Refund it if it qualifies.")
print(answer.content)
```

With automatic selection, Agloom makes a model call to analyze the request,
then answers it with one model call (DIRECT) or runs a multi-step workflow
(a topology). Pin a topology to skip analysis when you know which workflow
you need. Policies govern configured tools; checkpointing and telemetry are
opt-in.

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

    Allow, deny, or require approval for configured tool calls. Consequential
    tools can replay recorded results by business key. Unknown outcomes need
    reconciliation.

    [:octicons-arrow-right-24: Policies and approvals](concepts/policies.md)

-   :material-sync: **Objective-driven loops**

    ---

    Loop Engineering evaluates the objective, adapts within budgets, and stops
    with a typed reason. The default is one-shot.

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
- call tools with business consequences that need policy checks and, when
  required, approval; Agloom runs consequential actions at most once
  automatically per business key and holds unknown outcomes for reconciliation;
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
