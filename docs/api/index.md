# API reference

This reference is generated from the docstrings of the public API. Each page
documents one area; every public name appears on exactly one page.

## Import convention

Import public names from the top-level package:

```python
from agloom import AgentConfig, PolicyManager, TopologyConfig, create_agent
```

`A2AAuthorizer` is the only public name that is not exported from `agloom`;
import it from `agloom.a2a`, which exports all the A2A names. Names that start
with an underscore, and modules other than the top-level package and
`agloom.a2a`, are private and may change at any time.

## Public symbols by page

| Page | Symbols |
| --- | --- |
| [Agent](agent.md) | `create_agent`, `Agent`, `BREAKPOINT_INTERRUPT`; configuration: `AgentConfig`, `TopologyConfig`, `CapabilityConfig`, `CheckpointConfig`, `LoopConfig`, `ObservabilityConfig` |
| [Models](models.md) | Configuration: `ExecutionLimits`, `WorkerSpec`, `PipelineStage`, `TopologyName`, `ExecutionMode`; task analysis and decisions: `TaskAnalysis`, `ExecutionBlueprint`, `SuggestedWorker`, `SuggestedStage`, `ExecutionDecision`; extension points: `Strategy`, `StrategyEngine`, `ArchitectureSpec`, `ArchitectureCompiler`, `Topology`, `TopologyArtifact`, `TopologyBuildContext` |
| [Policy](policy.md) | `PolicyManager`, `APPROVAL_INTERRUPT`, `RECONCILIATION_INTERRUPT` |
| [Loop Engineering](loop.md) | Policy and results: `LoopPolicy`, `LoopResult`, `LoopState`, `LoopBudget`, `LoopHistoryEntry`, `LoopObservation`, `LoopEvaluation`, `LoopDecision`; enumerations: `ExecutionStatus`, `LoopPhase`, `LoopAction`, `LoopTerminationReason`, `ProgressStatus`, `ObjectiveStatus`; contracts: `LoopObserver`, `LoopEvaluator`, `AsyncLoopEvaluator`, `LoopController`; built-ins: `DefaultLoopObserver`, `DefaultLoopEvaluator`, `ModelLoopEvaluator`, `LoopAssessment`, `DefaultLoopController`, `IterationFailure`; `behavior_signals`, `LOOP_INTERRUPT` |
| [Capabilities](capabilities.md) | Catalog: `CapabilityDescriptor`, `CapabilityKind`, `CapabilityRegistry`, `InMemoryCapabilityRegistry`; routing: `CapabilityRouter`, `DefaultCapabilityRouter`, `CapabilitySelection`, `CapabilityFilter`, `AllowAllCapabilities` |
| [A2A](a2a.md) | `AgloomAgentExecutor`, `A2AUser`, `A2AAuthorizer`, `create_a2a_agent_card`, `create_a2a_handler`, `invoke_in_process`, `a2a_send_message_tool` |
| [Integrations](integrations.md) | Middleware: `SkillsMiddleware`, `SufficiencyMiddleware`, `ResourceAdmissionMiddleware`, `ToolOutputParsingMiddleware`, `context_middleware`, `behavior_middleware`; routing: `RetrievalLoomCapabilityRouter`; tools: `sandbox_tool`, `SandboxCommand` |
| [Observability](observability.md) | `Observer`, `AgentEvent`, `EventName`, `LoggingObserver`, `OpenTelemetryObserver`, `Telemetry`, `TelemetryConfig`, `LangfuseObserver` |
| [Errors](errors.md) | `AgloomError`; configuration: `ConfigurationError`, `PolicyConfigurationError`; execution: `ExecutionPaused`, `HarnessError`, `ExecutionError`, `ExecutionTerminated`, `WorkerTimeoutError`, `CancellationError`, `RecursionLimitError`, `PolicyViolationError`; selection and compilation: `TopologyError`, `TopologySelectionError`, `CompilationError`; capabilities: `CapabilityError`, `CapabilityResolutionError`; Loop Engineering: `LoopError`, `LoopBudgetExceededError`, `LoopDecisionError`, `LoopEvaluationError`, `LoopStateError` |

`agloom.__version__` holds the installed package version.

## Stability

- The public API is everything listed in this reference. Do not import from
  private modules.
- Agloom follows Semantic Versioning: breaking changes happen only in major
  releases, and each one is listed in the [changelog](../project/changelog.md).
