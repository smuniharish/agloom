# Configuration basics

[`create_agent`](../api/agent.md#agloom.create_agent) takes one
[`AgentConfig`](../api/agent.md#agloom.AgentConfig). Only `model` is required;
every other field has a default. This page lists every field of `AgentConfig`
and its sections with their defaults. The [Agent API reference](../api/agent.md)
has the full signatures.

```python
from agloom import AgentConfig, TopologyConfig, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        system_prompt="You are a concise support assistant.",
        topology=TopologyConfig(pattern="react"),
    )
)
```

`AgentConfig` and its sections are frozen Pydantic models that reject unknown
fields. Declarative settings (topologies, limits, loop bounds, breakpoints)
serialize with `model_dump()`. Runtime objects such as models, tools,
checkpointers, and observers are kept by identity and excluded from
serialization and `repr`.

## AgentConfig

| Field | Default | Description |
|---|---|---|
| `model` | required | Any LangChain `BaseChatModel`. Tools need tool calling; automatic selection, the Supervisor, Swarm, Planner, and Reflection decisions, and the model loop evaluator need structured output. |
| `tools` | `()` | LangChain tools or annotated functions (converted with LangChain's `@tool`). Names must be unique. |
| `system_prompt` | `None` | Trusted instructions for every model call that executes a request. Task analysis and loop evaluation use their own instructions. |
| `middleware` | `()` | LangChain `AgentMiddleware`, applied in order to every tool-capable agent and to DIRECT answers. Tools that middleware contributes are registered as capabilities and governed by `policy`. See [Middleware](../integrations/middleware.md). |
| `topology` | `TopologyConfig()` | DIRECT and topology selection, workers, and stages. |
| `limits` | `ExecutionLimits()` | Recursion, parallelism, plan length, handoffs, worker timeout, and wall-clock bounds. See [Execution limits and recursion](../concepts/limits.md). |
| `capabilities` | `CapabilityConfig()` | Application capabilities, routing, and MCP. |
| `policy` | `None` | A [`PolicyManager`](../api/policy.md#agloom.PolicyManager) enforcing an agentbarrier policy on every tool call. See [Policies and approvals](../concepts/policies.md). |
| `checkpoint` | `CheckpointConfig()` | Checkpointing, thread authorization, and breakpoints. |
| `loop` | `LoopConfig()` | Loop Engineering policy and components. One-shot by default. |
| `feedback` | `None` | A `FeedbackManager` from feedback-manager. Human feedback for the thread applies to every later loop iteration, and evaluator feedback is recorded. Requires the async API. |
| `refresh` | `None` | A `RefreshEngine` from refresh-engine, used by the loop's refresh action. Required by `LoopPolicy(allow_refresh=True)`. Requires the async API. |
| `observability` | `ObservabilityConfig()` | Observers and explainability. |

## TopologyConfig

How a request is executed. Pass it as `AgentConfig(topology=TopologyConfig(...))`.

| Field | Default | Description |
|---|---|---|
| `pattern` | `None` | `None` for automatic selection between DIRECT and all eight topologies, one topology name (`"planner"`) to pin it, or a list (`["planner", "supervisor"]`) as an allow-list. See [Execution selection](../concepts/execution-selection.md). |
| `composition` | `()` | Two to four distinct, non-Hybrid topologies for Hybrid, such as `["react", "reflection"]`. Required when `pattern` pins Hybrid or lists it; invalid when Hybrid cannot be selected. |
| `workers` | `()` | [`WorkerSpec`](../api/models.md#agloom.WorkerSpec) entries for Supervisor, Swarm, and Blackboard. Names must be unique; `FINISH` and `STOP` are reserved. |
| `stages` | `()` | [`PipelineStage`](../api/models.md#agloom.PipelineStage) entries for Pipeline. Names must be unique. |
| `max_reflections` | `1` | Review-and-revise rounds for Reflection, from 1 to 5. |
| `strategy` | `None` (uses `StrategyEngine()`) | A custom [`Strategy`](../api/models.md#agloom.Strategy) that maps a task analysis to DIRECT or a topology. |
| `compiler` | `None` (uses `ArchitectureCompiler()`) | A custom [`ArchitectureCompiler`](../api/models.md#agloom.ArchitectureCompiler), for example with replacement topology builders. |

```python
from agloom import ExecutionLimits, PipelineStage, TopologyConfig, WorkerSpec

agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        topology=TopologyConfig(
            workers=[
                WorkerSpec(name="researcher", description="Finds and cites facts."),
                WorkerSpec(name="writer", description="Writes the final answer."),
            ],
            stages=[
                PipelineStage(name="outline", instruction="Outline the answer."),
                PipelineStage(name="write", instruction="Write the full answer."),
            ],
            max_reflections=2,
        ),
        limits=ExecutionLimits(max_handoffs=6, max_workers=3),
    )
)
```

See [Topologies](../concepts/topologies.md).

## CapabilityConfig

Capabilities beyond the agent's tools. Pass it as
`AgentConfig(capabilities=CapabilityConfig(...))`.

| Field | Default | Description |
|---|---|---|
| `objects` | `{}` | Application services by name, such as `{"policy_store": store}`. They appear in routing and analysis, and your code runs them with `Agent.execute_capability`. |
| `registry` | `None` (uses `InMemoryCapabilityRegistry()`) | A custom [`CapabilityRegistry`](../api/capabilities.md#agloom.CapabilityRegistry), for example one shared with other components. Agloom registers the agent's tools, middleware tools, and services in it. |
| `router` | `None` (uses `DefaultCapabilityRouter()`) | A custom [`CapabilityRouter`](../api/capabilities.md#agloom.CapabilityRouter) that selects the capabilities offered per request. Routing is not authorization; that belongs to `policy`. |
| `mcp` | `None` | An `MCPRuntime` from mcp-capability-router that your application owns and registers servers on. Requires the async API. |

See [Capabilities and MCP](../concepts/capabilities.md).

## CheckpointConfig

Durable, resumable execution. Pass it as
`AgentConfig(checkpoint=CheckpointConfig(...))`.

| Field | Default | Description |
|---|---|---|
| `checkpointer` | `None` | A LangGraph checkpointer. Enables conversation memory per `thread_id`, pauses, approvals that resume, and recovery from interruptions. |
| `authorizer` | `None` | A `Callable[[str], bool]` that decides whether the current caller may use a `thread_id`. Required with a checkpointer; every invocation then needs `configurable.thread_id`. |
| `interrupt_before` | `()` | Topology node names to pause before. Requires a checkpointer and a single pinned `TopologyConfig.pattern`. |
| `interrupt_after` | `()` | Topology node names to pause after. Same requirements as `interrupt_before`. |

See [Memory and checkpointing](../concepts/memory.md) and
[Human-in-the-loop and resume](../guides/human-in-the-loop.md).

## LoopConfig

Loop Engineering components. Pass it as `AgentConfig(loop=LoopConfig(...))`.

| Field | Default | Description |
|---|---|---|
| `policy` | `LoopPolicy()` (one-shot) | Iteration, duration, tool-call, retry, and replan budgets, plus the permitted adaptations. |
| `observer` | `None` (uses `DefaultLoopObserver()`) | A custom [`LoopObserver`](../api/loop.md#agloom.LoopObserver) that turns iteration results into observations. |
| `evaluator` | `None` (see description) | A custom [`LoopEvaluator`](../api/loop.md#agloom.LoopEvaluator). Without one, Agloom uses `ModelLoopEvaluator` when `policy.max_iterations > 1` and no custom `observer` is set, otherwise `DefaultLoopEvaluator`. |
| `controller` | `None` (uses `DefaultLoopController()`) | A custom [`LoopController`](../api/loop.md#agloom.LoopController) that chooses the next action within the policy. |

See [Loop Engineering](../concepts/loop-engineering.md) and the
[Loops guide](../guides/loops.md).

## ObservabilityConfig

Runtime events and explainability. Pass it as
`AgentConfig(observability=ObservabilityConfig(...))`.

| Field | Default | Description |
|---|---|---|
| `observers` | `()` | [`Observer`](../api/observability.md#agloom.Observer) instances, such as `Telemetry.observer()` or `LoggingObserver()`, or plain callables that receive every [`AgentEvent`](../api/observability.md#agloom.AgentEvent). |
| `explainability` | `None` | An `XAIRuntime` from agxai that records evidence and decisions for analysis, DIRECT, topologies, and the loop evaluator; available as `agent.xai`. |

See [Observability](../concepts/observability.md).

## Validation

Declarative mistakes fail when the configuration is built: constructing an
`AgentConfig` or a section raises Pydantic's `ValidationError` when, among
other checks:

- a field name is unknown (for example `pattern=` passed to `AgentConfig`
  instead of `TopologyConfig`);
- `model` is not a LangChain chat model, or `max_reflections` is outside 1 to 5;
- `pattern` names an unknown topology, is an empty list, or repeats a topology;
- Hybrid can be selected without a `composition`, or `composition` is given
  when Hybrid cannot be selected;
- worker or stage names repeat, or a worker uses a reserved name;
- `interrupt_before` or `interrupt_after` is set without a checkpointer or
  without a single pinned `pattern`;
- a checkpointer is set without an `authorizer`;
- `LoopPolicy(allow_refresh=True)` is set without `refresh`;
- `LoopPolicy(allow_topology_change=True)` is combined with a single pinned
  `pattern`.

`create_agent` then raises
[`ConfigurationError`](../api/errors.md#agloom.ConfigurationError) when:

- it is given anything other than an `AgentConfig`;
- tool or capability names repeat;
- a `consequential=` tool of the policy is not configured and no MCP runtime
  is set;
- the policy governs a tool whose arguments it cannot judge, or a string
  idempotency key does not name a string argument of the tool;
- automatic selection or an allow-list is configured with a model that does
  not support structured output.

A pinned topology is compiled immediately, so its errors also surface at
creation: for example, a Supervisor without workers raises
`ConfigurationError`, and an unknown breakpoint node raises
[`CompilationError`](../api/errors.md#agloom.CompilationError).

## Combine configuration options

[`examples/24_complete_configuration.py`](https://github.com/smuniharish/agloom/blob/master/examples/24_complete_configuration.py)
combines tool approvals, checkpoints, feedback, and metrics in a local
support-agent demo with a scripted model. Its temporary and in-memory
backends do not provide restart recovery.
