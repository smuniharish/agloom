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

::: agloom.Strategy

::: agloom.StrategyEngine

::: agloom.ArchitectureSpec

::: agloom.ArchitectureCompiler

::: agloom.Topology

::: agloom.TopologyArtifact

::: agloom.TopologyBuildContext
