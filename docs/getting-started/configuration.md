# Configuration

[`create_agent`](../api/agent.md#agloom.create_agent) takes one
[`AgentConfig`](../api/agent.md#agloom.AgentConfig); only `model` is required.
`AgentConfig` groups the configuration into sections:
[`TopologyConfig`](../api/agent.md#agloom.TopologyConfig),
[`CapabilityConfig`](../api/agent.md#agloom.CapabilityConfig),
[`CheckpointConfig`](../api/agent.md#agloom.CheckpointConfig),
[`LoopConfig`](../api/agent.md#agloom.LoopConfig), and
[`ObservabilityConfig`](../api/agent.md#agloom.ObservabilityConfig). This guide
walks through every field, grouped by concern.

```python
from agloom import AgentConfig, create_agent

agent = create_agent(AgentConfig(model=model, tools=[order_status]))
```

All configuration models are frozen Pydantic models that reject unknown
fields. Declarative settings (topologies, limits, loop bounds, breakpoints)
serialize with `model_dump()`; runtime objects such as models, tools,
checkpointers, and observers are kept by identity and excluded from
serialization and `repr`.

## Model and instructions

`AgentConfig` fields:

| Field | Default | Description |
|---|---|---|
| `model` | required | Any LangChain `BaseChatModel`. Tools need tool calling; automatic selection, the Supervisor, Swarm, Planner, and Reflection decisions, and the model loop evaluator need structured output. |
| `tools` | `()` | LangChain tools or annotated functions (converted with LangChain's `@tool`). Names must be unique. |
| `system_prompt` | `None` | Trusted instructions for every model call that executes the request: DIRECT answers, every worker, stage, and step, and the topologies' routing, planning, and review decisions. Task analysis and loop evaluation use their own instructions. |

## Execution selection

[`TopologyConfig`](../api/agent.md#agloom.TopologyConfig) fields, passed as
`AgentConfig(topology=TopologyConfig(...))`:

| Field | Default | Description |
|---|---|---|
| `pattern` | `None` | `None` for automatic selection, one topology name (`"planner"`) to pin it, or a list (`["planner", "supervisor"]`) as an allow-list. See [Execution selection](../guide/concepts/execution-selection.md). |
| `composition` | `()` | Two to four distinct, non-Hybrid topologies for Hybrid, such as `["react", "reflection"]`. Valid only when Hybrid can be selected, and required when `pattern` pins Hybrid or lists it in an allow-list. |
| `strategy` | `StrategyEngine()` | A custom [`Strategy`](../api/models.md#agloom.Strategy) mapping a task analysis to DIRECT or a topology. |
| `compiler` | `ArchitectureCompiler()` | A custom [`ArchitectureCompiler`](../api/models.md#agloom.ArchitectureCompiler), for example with replacement topology builders. |

## Topology configuration

More `TopologyConfig` fields, and the top-level `AgentConfig.limits`:

| Field | Default | Description |
|---|---|---|
| `workers` | `()` | [`WorkerSpec`](../api/models.md#agloom.WorkerSpec) entries (`name`, `description`, `instructions`) for Supervisor, Swarm, and Blackboard. Names must be unique; `FINISH` and `STOP` are reserved. |
| `stages` | `()` | [`PipelineStage`](../api/models.md#agloom.PipelineStage) entries (`name`, `instruction`, optional `transform`) for Pipeline. |
| `max_reflections` | `1` | Review-and-revise rounds for Reflection, from 1 to 5. |
| `limits` (on `AgentConfig`) | `ExecutionLimits()` | Recursion, parallelism, plan length, handoffs, worker timeout, and wall-clock bounds. See [Execution limits and recursion](../guide/concepts/limits.md). |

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

## Capabilities

[`CapabilityConfig`](../api/agent.md#agloom.CapabilityConfig) fields, passed as
`AgentConfig(capabilities=CapabilityConfig(...))`:

| Field | Default | Description |
|---|---|---|
| `objects` | `{}` | Application services by name: `{"policy_store": store}`. They appear in routing and analysis, and your code runs them with `execute_capability`. |
| `router` | `DefaultCapabilityRouter()` | Routing per request: a [`CapabilityFilter`](../api/capabilities.md#agloom.CapabilityFilter), `embeddings`, `retriever`, `reranker`, and `max_results`. Calls to tools that were not offered are refused; routing is not authorization, which belongs to `policy`. |
| `registry` | in-memory | A custom [`CapabilityRegistry`](../api/capabilities.md#agloom.CapabilityRegistry), for example one shared with other components. Agloom registers the agent's tools, middleware tools, and services in it. |
| `mcp` | `None` | An `MCPRuntime` from mcp-capability-router that your application owns and registers servers on, with `refresh=RefreshPolicy(on_register=True)` (or `await runtime.refresh()`) so that their capabilities are discovered. Requires the async API. |

See [Capabilities and MCP](../guide/concepts/capabilities.md).

## Middleware

`AgentConfig` field:

| Field | Default | Description |
|---|---|---|
| `middleware` | `()` | LangChain `AgentMiddleware` applied, in order, to every tool-capable agent and to DIRECT answers: ContextSage, BehaviorWeave, PII redaction, retries, and more. Tools that middleware contributes are registered as capabilities and governed by `policy`. |

See [Integrations via LangChain middleware](../integrations/middleware.md).

## Policy

`AgentConfig` field:

| Field | Default | Description |
|---|---|---|
| `policy` | `None` | A [`PolicyManager`](../api/policy.md#agloom.PolicyManager) enforcing an agentbarrier policy on every tool call, including middleware tools and `execute_capability` calls. Tools the policy always denies are removed; every `consequential=` tool must be configured (or come from MCP). |

See [Policies and approvals](../guide/concepts/policies.md) and
[Writing policies](../guide/how-to/writing-policies.md).

## Persistence and human-in-the-loop

[`CheckpointConfig`](../api/agent.md#agloom.CheckpointConfig) fields, passed as
`AgentConfig(checkpoint=CheckpointConfig(...))`:

| Field | Default | Description |
|---|---|---|
| `checkpointer` | `None` | A LangGraph checkpointer. Enables conversation memory per `thread_id`, pauses, approvals that resume, and recovery from interruptions. |
| `authorizer` | `None` | `Callable[[str], bool]` that decides whether the current caller may use a `thread_id`. **Required** with a checkpointer; every invocation then needs `configurable.thread_id`. |
| `interrupt_before` | `()` | Topology node names to pause before. Requires a checkpointer and a single explicit `TopologyConfig.pattern`. |
| `interrupt_after` | `()` | Topology node names to pause after. Requires a checkpointer and a single explicit `TopologyConfig.pattern`. |

Node names are topology specific, which is why breakpoints need a pinned
topology. See [Topologies](../guide/concepts/topologies.md) for node names and
[Human-in-the-loop and resume](../guide/how-to/human-in-the-loop.md).

## Loop Engineering

[`LoopConfig`](../api/agent.md#agloom.LoopConfig) fields, passed as
`AgentConfig(loop=LoopConfig(...))`:

| Field | Default | Description |
|---|---|---|
| `policy` | `LoopPolicy()` (one-shot) | Iteration, duration, tool-call, retry, and replan budgets, plus permitted adaptations. |
| `observer` | `DefaultLoopObserver()` | Turns iteration results into observations. |
| `evaluator` | see description | Judges observations. Defaults to a `ModelLoopEvaluator` when `max_iterations > 1` and no custom observer is set, otherwise to the deterministic `DefaultLoopEvaluator`. |
| `controller` | `DefaultLoopController()` | Chooses the next action within the policy. |

Two related top-level `AgentConfig` fields:

| Field | Default | Description |
|---|---|---|
| `feedback` | `None` | A `FeedbackManager` from feedback-manager: human feedback submitted for the thread applies to every later iteration, and evaluator feedback is recorded. Requires the async API. |
| `refresh` | `None` | A `RefreshEngine` from refresh-engine used by the `refresh` action. Required by `LoopPolicy(allow_refresh=True)`. Requires the async API. |

See [Loop Engineering](../guide/concepts/loop-engineering.md) and the
[Loops guide](../guide/how-to/loops.md).

## Observability

[`ObservabilityConfig`](../api/agent.md#agloom.ObservabilityConfig) fields,
passed as `AgentConfig(observability=ObservabilityConfig(...))`:

| Field | Default | Description |
|---|---|---|
| `observers` | `()` | [`Observer`](../api/observability.md#agloom.Observer) instances, such as `Telemetry.observer()` or `LoggingObserver()`, or plain callables receiving every [`AgentEvent`](../api/observability.md#agloom.AgentEvent). |
| `explainability` | `None` | An `XAIRuntime` from agxai instrumenting analysis, DIRECT, topologies, and the loop evaluator; available as `agent.xai`. |

See [Observability](../guide/concepts/observability.md).

## Validation rules

Declarative mistakes fail when the configuration is constructed: building an
`AgentConfig` or one of its sections raises Pydantic's `ValidationError` when,
among other checks:

- a field name is unknown (for example the 2.x keyword `pattern=` passed to
  `AgentConfig` instead of `TopologyConfig`);
- `model` is not a LangChain chat model, or `max_reflections` is outside 1 to 5;
- `pattern` names an unknown topology, is empty, or repeats a topology;
- `pattern` pins Hybrid or lists it in an allow-list without `composition`, or
  `composition` is given when Hybrid cannot be selected;
- worker or stage names repeat, or a worker uses a reserved name;
- `interrupt_before` or `interrupt_after` is set without a checkpointer, or
  without a single explicit `pattern`;
- a checkpointer is set without an `authorizer`;
- `LoopPolicy(allow_refresh=True)` is set without `refresh`;
- `LoopPolicy(allow_topology_change=True)` is combined with a single explicit
  `pattern` (topology change needs automatic selection or an allow-list).

`create_agent` then checks the tools against the policy and raises
[`ConfigurationError`](../api/errors.md#agloom.ConfigurationError) when:

- it is given anything but an `AgentConfig`;
- tool or capability names repeat;
- a `consequential=` tool of the policy is not configured and no MCP runtime
  is set;
- the policy governs a tool whose arguments it cannot judge, or a string
  idempotency key does not name an argument of the tool that can be a string
  (see [The arguments the policy judges](../guide/concepts/policies.md#the-arguments-the-policy-judges)).

A pinned topology is compiled immediately, so its errors also surface at
creation: a Supervisor without workers raises `ConfigurationError`, and an
unknown breakpoint node raises [`CompilationError`](../api/errors.md#agloom.CompilationError).

## Every field in one place

[`examples/24_complete_configuration.py`](https://github.com/smuniharish/agloom/blob/master/examples/24_complete_configuration.py)
constructs agents that together exercise every `AgentConfig` field.

??? example "examples/24_complete_configuration.py"

    ```python
    --8<-- "examples/24_complete_configuration.py"
    ```
