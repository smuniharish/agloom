# Models

Immutable configuration and execution-selection models, plus the extension
points used by [`create_agent`](agent.md#agloom.create_agent) (`TopologyConfig(strategy=...)` and
`TopologyConfig(compiler=...)`).

## Configuration

::: agloom.ExecutionLimits

::: agloom.WorkerSpec

::: agloom.PipelineStage

::: agloom.TopologyName

::: agloom.HYBRID_MIN_TOPOLOGIES

::: agloom.HYBRID_MAX_TOPOLOGIES

::: agloom.ExecutionMode

## Task analysis and execution decisions

::: agloom.TaskAnalysis

::: agloom.ExecutionBlueprint

::: agloom.SuggestedWorker

::: agloom.SuggestedStage

::: agloom.ExecutionDecision

## Extension points

The [evidence-review example](../examples/index.md#policies-capabilities-and-composition)
shows how a strategy selects a custom Pipeline builder and how the result is
checked by a loop evaluator. When replacing a built-in topology, preserve its
graph input and output shape. For example, a Pipeline replacement accepts the
task, messages, and context and returns `output` plus optional `loop` signals;
a ReAct replacement returns `messages`.

::: agloom.Strategy

::: agloom.StrategyEngine

::: agloom.ArchitectureSpec

::: agloom.ArchitectureCompiler

::: agloom.Topology

::: agloom.TopologyArtifact

::: agloom.TopologyBuildContext
