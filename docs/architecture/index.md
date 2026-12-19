# Architecture

Agloom composes LangChain agents and LangGraph workflows inside your
application. The application owns the model, policies, storage, and
external service connections.

![Agloom architecture](../assets/diagrams/architecture-light.png#only-light)
![Agloom architecture](../assets/diagrams/architecture-dark.png#only-dark)

## Components

| Component | Responsibility | You configure it with |
|---|---|---|
| **Agent** | The public entry point: a LangChain `Runnable` with `invoke`, `stream`, `resume`, `invoke_loop`, and async variants | [`create_agent(AgentConfig(...))`](../api/agent.md#agloom.create_agent) |
| **Loop Engineering** | Evaluates the objective after each execution and decides to finish, adapt, pause, or stop, within budgets | [`LoopConfig`](../api/agent.md#agloom.LoopConfig) and [`LoopPolicy`](../api/loop.md#agloom.LoopPolicy) |
| **Capability routing** | Selects the tools, application services, and MCP capabilities relevant to the request | [`CapabilityConfig`](../api/agent.md#agloom.CapabilityConfig) |
| **Execution selection** | Chooses DIRECT or one topology for the request | [`TopologyConfig`](../api/agent.md#agloom.TopologyConfig) |
| **Topologies** | Eight bounded multi-step structures in which tool-capable workers run | `TopologyConfig` and [`ExecutionLimits`](../api/models.md#agloom.ExecutionLimits) |
| **Middleware** | Your LangChain `AgentMiddleware`, applied to every tool-capable worker | `AgentConfig(middleware=[...])` |
| **Policy** | Allows, denies, or requires approval for governed tool calls; records and reconciles consequential actions | [`PolicyManager`](../api/policy.md#agloom.PolicyManager) |
| **Checkpointer** | Keeps conversations and paused runs; restart recovery needs a durable backend | [`CheckpointConfig`](../api/agent.md#agloom.CheckpointConfig) |
| **Observers** | Receive runtime events for logs, traces, and metrics | [`ObservabilityConfig`](../api/agent.md#agloom.ObservabilityConfig) |

## Request lifecycle

Agloom's own execution, routing, and continuation methods accept typed request
objects. LangChain `Runnable` methods and A2A SDK callbacks retain their
framework-provided signatures.

![Request lifecycle](../assets/diagrams/request-lifecycle-light.png#only-light)
![Request lifecycle](../assets/diagrams/request-lifecycle-dark.png#only-dark)

1. **Admission.** The agent accepts text, messages, or a mapping. With a
   checkpointer, your thread authorizer must accept the `thread_id` before
   anything runs.
2. **Routing.** The capabilities relevant to the request are selected from the
   catalog. Tools the policy always denies are never offered.
3. **Selection.** A pinned topology runs without task analysis. Otherwise a structured task
   analysis chooses DIRECT or the lightest suitable topology, within your
   allow-list. See [Execution selection](../concepts/execution-selection.md).
4. **Execution.** DIRECT makes one model call. A topology coordinates model
   calls and tools; application middleware and a configured policy govern
   tool execution.
5. **Assessment.** Loop Engineering evaluates the result against the objective
   and decides to complete, run another iteration, pause, or stop. The default
   policy is one-shot.
6. **Result.** `invoke` returns the answer, raises
   [`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused) when the run
   waits for a person, or raises the failure. `invoke_loop` returns a
   [`LoopResult`](../api/loop.md#agloom.LoopResult) with the full loop state.

Observers and the custom stream can receive
[runtime events](../concepts/observability.md) as requests progress.

## Trust boundaries

- **Trusted instructions** come only from `system_prompt` and your topology
  configuration, such as worker and stage instructions, and from reviewed
  skills registered for `SkillsMiddleware`.
- **Input messages** may contain only user and assistant turns. System and tool
  messages are rejected, so callers cannot inject instructions or forge tool
  results.
- **Generated guidance is data.** Task-analysis notes, loop feedback, previous
  results, and human feedback reach the model as labelled data in the user
  turn, never as system instructions.
- **The policy has the last word on tool calls.** It judges the validated
  arguments the tool will receive, after your middleware has run, for model
  tool calls and for `execute_capability` alike. Routing narrows what is
  offered; only the policy authorizes.
- **Agloom is not a sandbox.** Isolate code execution, credentials, and network
  access at the tool and infrastructure level.

## Operational characteristics

- **Async integrations.** Use the async API for agents with async-only
  components, including MCP, refresh, feedback, and retrieval routing.
- **Conversation memory.** With a checkpointer, each `thread_id` keeps its
  conversation: send only the new user message on every turn. See
  [Memory and checkpoints](../concepts/memory.md).
- **Strict serialization.** Agloom checkpoints only JSON-compatible values and
  LangChain messages, so it runs with LangGraph strict serialization
  (`LANGGRAPH_STRICT_MSGPACK=true`).
- **Cooperative cancellation.** `agent.stop()` asks active invocations to
  stop at a runtime boundary. It does not preempt blocking code or remote
  work; those operations need their own deadlines and cleanup.
- **Bounded execution.** Depth, child executions, parallelism, plan length,
  handoffs, iterations, tool calls, and time are limited. See
  [Limits and recursion](../concepts/limits.md).
- **Failure isolation.** An observer that raises is logged and skipped; it
  never changes the outcome of a run.
- **Your process, your infrastructure.** Agloom runs inside your application.
  You choose the model, checkpointer, policy store, and telemetry backend.

## Extension points

| To customize | Provide |
|---|---|
| How DIRECT or a topology is chosen | A [`Strategy`](../api/models.md#agloom.Strategy) in `TopologyConfig(strategy=...)` |
| How a topology is built | Your [`Topology`](../api/models.md#agloom.Topology) builders in `TopologyConfig(compiler=ArchitectureCompiler(topologies={...}))` |
| Which capabilities a request sees | A router, registry, or [`CapabilityFilter`](../api/capabilities.md#agloom.CapabilityFilter) in `CapabilityConfig` |
| How loop iterations are judged and decided | `LoopConfig(observer=..., evaluator=..., controller=...)` |
| Model and tool behavior | Any LangChain `AgentMiddleware` in `AgentConfig(middleware=[...])` |
| Telemetry | An [`Observer`](../api/observability.md#agloom.Observer) or any callable in `ObservabilityConfig(observers=[...])` |
