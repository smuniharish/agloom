# Strategies and topologies

## Strategy

After analysis, the strategy chooses DIRECT or one topology from the
`TaskAnalysis`:

```python
from agloom import (
    AgentConfig,
    ExecutionDecision,
    ExecutionMode,
    StrategyEngine,
    TaskAnalysis,
    TopologyConfig,
    TopologyName,
    create_agent,
)


class PreferPlanner:
    def __init__(self) -> None:
        self._default = StrategyEngine()

    def decide(self, analysis: TaskAnalysis, candidates=None, *, allow_direct=True):
        if analysis.requires_ordering and (
            candidates is None or TopologyName.PLANNER in candidates
        ):
            return ExecutionDecision(
                mode=ExecutionMode.TOPOLOGY,
                topology=TopologyName.PLANNER,
                reason="ordered work",
            )
        return self._default.decide(analysis, candidates, allow_direct=allow_direct)


agent = create_agent(
    AgentConfig(
        model=model, tools=tools, topology=TopologyConfig(strategy=PreferPlanner())
    )
)
```

- `candidates` is the allow-list from `TopologyConfig(pattern=[...])`, or `None` for every
  topology. Return only a listed topology.
- Return DIRECT only when `allow_direct` is true.
- `ExecutionDecision` requires `topology` exactly when `mode` is
  `ExecutionMode.TOPOLOGY`, and a non-empty `reason`.
- Delegate to `StrategyEngine` for everything you do not change.
- `TaskAnalysis` fields: `complexity`, `estimated_steps`, `requires_tools`,
  `requires_decomposition`, `requires_parallelism`, `requires_delegation`,
  `requires_handoffs`, `requires_shared_workspace`, `requires_ordering`,
  `requires_validation`, `requires_composition`, `missing_capabilities`,
  `rationale`, `blueprint`.
- An explicit single `TopologyConfig(pattern=...)` skips analysis and the strategy.

## Topology builders

`ArchitectureCompiler(topologies={TopologyName.X: builder})` replaces the
built-in builder for one topology. A builder has a `name` and
`build(context) -> TopologyArtifact(name, graph)`:

```python
from agloom import ArchitectureCompiler, TopologyArtifact, TopologyName


class TerseReAct:
    name = TopologyName.REACT

    def build(self, context):
        graph = context.agent("Answer in at most three sentences.", name="react")
        return TopologyArtifact(name=TopologyName.REACT, graph=graph)


agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        topology=TopologyConfig(
            compiler=ArchitectureCompiler(topologies={TopologyName.REACT: TerseReAct()})
        ),
    )
)
```

- The set of topology names is fixed; you replace builders, you do not add
  topologies.
- The builder's `name` must equal the key, and the artifact's `name` must
  equal the topology, or the compiler raises `ConfigurationError` or
  `CompilationError`.
- Build workers with `context.agent(...)` so they get the routed tools and
  the middleware stack, including the policy. Use `context.decision(schema,
  name=...)` for structured routing decisions and `context.writer(...)` for
  final answers. Pass `context.compile_options()` to `StateGraph.compile` so
  breakpoints keep working.
- Hybrid compositions call `context.compile_child(topology)`.

## Testing

Use `assets/scripted_model.py` to script the analysis and decisions, then
assert on the `TOPOLOGY_SELECTED` event an observer receives. Keep the
built-in builders' node names if breakpoints or resumes depend on them.
