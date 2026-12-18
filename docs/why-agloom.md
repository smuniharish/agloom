# Why Agloom

One LangChain agent might handle a greeting, investigate several sources, or
request a refund. Agloom lets your application choose how each request runs
and which tool calls need approval. For work that takes several iterations,
you can also check whether the agent met its objective before it stops.

## The problems Agloom solves

| Problem | Typical approach | With Agloom |
|---|---|---|
| Simple requests go through the same workflow as complex ones | One planner or multi-agent graph handles every request, including greetings | After an analysis call, simple requests use DIRECT; requests that need orchestration use a suitable topology |
| One graph does not fit every task | Workflow code accumulates branches for each new kind of request | Eight bounded topologies with explicit semantics, selected per request or pinned by you |
| The model plans work it cannot perform | Routing ignores the real tool inventory | Analysis uses the capabilities available for the request and tells the agent to report actions it cannot perform |
| Tools have side effects | A prompt asks the model to be careful | Policies allow, deny, or require approval before a tool runs. Agloom audits consequential actions, runs them at most once automatically per business key, and replays recorded results. An operator reconciles unknown outcomes. |
| A finished run is not a finished job | The app re-prompts ad hoc, or loops until a timeout | Loop Engineering evaluates the objective, adapts within policy, and stops with an explicit reason |
| Multi-agent work grows without bounds | Recursion, handoffs, and fan-out are unbounded | Depth, child count, parallelism, plan length, handoffs, and wall-clock time are bounded |
| Integrations become parallel systems | Each library needs its own adapter and lifecycle | Local tools, services, and MCP share one catalog; ecosystem behavior plugs in as standard LangChain middleware |
| Operations are opaque | Logs do not connect requests, decisions, and tool calls | A stable event catalog feeds structured logs, OpenTelemetry (and through it Prometheus), and Langfuse |

## Design principles

**Choose how each request runs.** In automatic mode, a structured analysis
call determines whether the request needs tools or a workflow. If it needs
neither, DIRECT answers in one model call. Pin a topology with
`TopologyConfig(pattern="planner")` to skip analysis, or constrain selection
with an allow-list.

**Bounded by construction.** Every topology, recursive child, fan-out, and loop
iteration runs under explicit, validated limits. Nothing loops forever by
accident, and every stop has a typed reason.

**Side effects are governed, not suggested.** Policy is enforced in code,
between the model and the tool, by [agentbarrier](https://pypi.org/project/agentbarrier/).
Tools the policy denies outright are never shown to the model.

**Objectives over runs.** [Loop Engineering](concepts/loop-engineering.md)
wraps any execution in a deterministic outer loop that measures objective
progress rather than trusting a single successful run.

![Inner model/tool loop inside the outer objective loop](assets/diagrams/inner-outer-loop-light.png#only-light)
![Inner model/tool loop inside the outer objective loop](assets/diagrams/inner-outer-loop-dark.png#only-dark)

**Standards over adapters.** Agloom uses established components rather than
inventing its own: agents are LangChain runnables, topologies are LangGraph
graphs, persistence is a LangGraph checkpointer, extensions are LangChain
`AgentMiddleware`, and remote capabilities use MCP and A2A. You keep using the
tools you already know.

**Untrusted text stays data.** Task analysis notes, loop feedback, and previous
results reach the model as clearly labelled data in the user turn, never as
system instructions. Input messages may contain only user and assistant turns;
trusted instructions belong in `system_prompt` and in reviewed skills your
application registers for `SkillsMiddleware`.

**Your application owns infrastructure.** Agloom runs inside your process. You
choose the model, the checkpointer, the policy store, the job queue, and the
observability stack.

## What Agloom is not

- **Not a model provider or a hosted platform.** Bring any LangChain chat
  model; deploy wherever your application runs.
- **Not a replacement for LangGraph.** Every topology is a LangGraph graph, and
  the agent composes with other graphs as a node or sub-agent.
- **Not a sandbox.** Policies decide which tool calls may run; isolate code
  execution and credentials at the tool and infrastructure level.

## When Agloom fits

Choose Agloom if some requests need several steps and others need only a
model response. It also fits applications that need approval for certain
tool calls, explicit reasons for stopping long-running work, or a shared
runtime for local tools, services, and MCP servers. Agloom runs consequential
actions at most once automatically per business key. It can replay a recorded
result and holds unknown outcomes for reconciliation.

## Next steps

- [Install Agloom](getting-started/installation.md) and run the [Quickstart](getting-started/quickstart.md).
- Understand the [architecture](architecture/index.md).
- Browse the [examples](examples/index.md).
