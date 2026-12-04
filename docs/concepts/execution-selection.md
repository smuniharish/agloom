# Execution selection

For every request, Agloom decides how to execute it: DIRECT (one model call
without tools) or one of eight [topologies](topologies.md). This page explains
how that choice is made and how to pin or constrain it with
`TopologyConfig(pattern=...)`.

![Execution selection](../assets/diagrams/execution-selection-light.png#only-light)
![Execution selection](../assets/diagrams/execution-selection-dark.png#only-dark)

## Three modes

| `TopologyConfig(pattern=...)` | Behavior | Task-analysis call |
|---|---|---|
| `None` (default) | **Automatic.** DIRECT or any of the eight topologies | One per request |
| `["planner", "supervisor"]` | **Allow-list.** Exactly one of the listed topologies, never DIRECT | One per request |
| `"planner"` | **Explicit.** Always this topology | None |

```python
from agloom import AgentConfig, TopologyConfig, create_agent

automatic = create_agent(AgentConfig(model=model, tools=tools))
constrained = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        topology=TopologyConfig(pattern=["planner", "supervisor"]),
    )
)
pinned = create_agent(
    AgentConfig(model=model, tools=tools, topology=TopologyConfig(pattern="planner"))
)
```

Topology names are case-insensitive strings or
[`TopologyName`](../api/models.md#agloom.TopologyName) values. An allow-list
must be non-empty and free of duplicates, and `"direct"` is not a valid entry;
invalid values raise Pydantic's `ValidationError` when the configuration is
created. An allow-list selects one topology per request; to run several
topologies in sequence, use [Hybrid](topologies.md#hybrid).

## Task analysis

In automatic and allow-list modes, the model first produces a structured
[`TaskAnalysis`](../api/models.md#agloom.TaskAnalysis). The analysis describes
the task; it does not answer it. It records the task's complexity, its
estimated number of steps, and which requirements apply, such as tool use,
decomposition, parallel subtasks, delegation to specialists, peer handoffs, a
shared workspace, ordered stages, review, or a sequence of topologies.

The analysis sees the capabilities routed for the request (names,
descriptions, and kinds) and your configured workers and stages. The task and
this inventory are passed to the model as untrusted data.

!!! note "Missing capabilities are reported, not improvised"

    When the user asks for an action that no routed tool can perform, the
    analysis lists it in `missing_capabilities`. The selected execution is told
    not to claim those actions and to say what cannot be done, and the
    `TopologySelected` event reports how many actions were missing.

## How the choice is made

A [`Strategy`](../api/models.md#agloom.Strategy) maps the analysis to an
[`ExecutionDecision`](../api/models.md#agloom.ExecutionDecision). The default
[`StrategyEngine`](../api/models.md#agloom.StrategyEngine) is deterministic:

- a task with no requirement for tools or orchestration runs **DIRECT**
  (automatic mode only);
- otherwise, the topology that matches the task's dominant requirement is
  chosen; the API reference of `StrategyEngine` lists the order;
- with an allow-list that does not contain that topology, the listed topology
  that satisfies the most requirements is chosen, and ties go to the earlier
  entry in your list.

Every decision is reported in the `TopologySelected` event with its `mode`,
`topology`, and `reason`; see the
[event catalog](observability.md#event-catalog).

Two features select within the same bounds:

- Recursive children always use automatic selection within
  `ExecutionLimits.allowed_nested_topologies`, even when the parent pins a
  topology; see [Limits and recursion](limits.md#recursion).
- Loop Engineering can request a different topology for the next iteration
  only with `LoopPolicy(allow_topology_change=True)`, which requires automatic
  selection or an allow-list, and only within your `pattern`.

## Workers, stages, and compositions

Supervisor, Swarm, and Blackboard need workers, Pipeline uses stages, and
Hybrid needs a composition. Configured values always take precedence:

| Configured | Used for |
|---|---|
| `TopologyConfig(workers=[WorkerSpec(...)])` | Every Supervisor, Swarm, and Blackboard run |
| `TopologyConfig(stages=[PipelineStage(...)])` | Every Pipeline run |
| `TopologyConfig(composition=[...])` | Every Hybrid run; required when `pattern` names Hybrid |

Without configured values, the analysis may propose workers, stages, or a
composition in its `blueprint`; proposals are validated before use. Pipeline
falls back to three default stages (analyze, draft, finalize). If the selected
topology still cannot run, for example Supervisor without any workers, Agloom
raises [`TopologySelectionError`](../api/errors.md#agloom.TopologySelectionError).

The blueprint can also carry task-specific notes (objective, constraints,
success criteria). They reach the execution as labelled data in the user turn,
never as system instructions, and never grant capabilities.

## Requirements and costs

- Automatic and allow-list modes need a chat model that supports structured
  output. Otherwise `create_agent` raises
  [`ConfigurationError`](../api/errors.md#agloom.ConfigurationError) and
  suggests pinning a topology.
- Task analysis adds one model call per request, one per Loop Engineering
  iteration, and one per recursive child. Pin a topology for latency-sensitive
  paths where the right structure is known.

## Custom strategies

Pass any object implementing the [`Strategy`](../api/models.md#agloom.Strategy)
protocol as `TopologyConfig(strategy=...)`. For example, to review every task
that requires validation with Reflection:

```python
from agloom import (
    AgentConfig,
    ExecutionDecision,
    ExecutionMode,
    StrategyEngine,
    TopologyConfig,
    TopologyName,
    create_agent,
)


class ReviewFirst(StrategyEngine):
    def decide(self, analysis, candidates=None, *, allow_direct=True):
        if analysis.requires_validation and (
            candidates is None or TopologyName.REFLECTION in candidates
        ):
            return ExecutionDecision(
                mode=ExecutionMode.TOPOLOGY,
                topology=TopologyName.REFLECTION,
                reason="validated tasks are always reviewed",
            )
        return super().decide(analysis, candidates, allow_direct=allow_direct)


agent = create_agent(
    AgentConfig(
        model=model, tools=tools, topology=TopologyConfig(strategy=ReviewFirst())
    )
)
```

`candidates` is your allow-list (or `None` in automatic mode), and
`allow_direct` is `False` when DIRECT is not permitted.
