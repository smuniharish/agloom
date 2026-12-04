# API reference

Generated from the docstrings of the public API. Everything below is
importable from the top-level `agloom` package, except `A2AAuthorizer`, which
is imported from `agloom.a2a`, where all the A2A names are defined. Names that
start with an underscore, and private modules, may change at any time.

| Page | Contents |
| --- | --- |
| [Agent](agent.md) | [`create_agent`](agent.md#agloom.create_agent), [`Agent`](agent.md#agloom.Agent), `BREAKPOINT_INTERRUPT` |
| [Agent configuration](agent.md#configuration) | [`AgentConfig`](agent.md#agloom.AgentConfig) and its sections `TopologyConfig`, `CapabilityConfig`, `CheckpointConfig`, `LoopConfig`, `ObservabilityConfig` |
| [Models](models.md) | Configuration (`ExecutionLimits`, `WorkerSpec`, `PipelineStage`, `TopologyName`, `ExecutionMode`); task analysis and execution decisions (`TaskAnalysis`, `ExecutionBlueprint`, `SuggestedWorker`, `SuggestedStage`, `ExecutionDecision`); extension points (`Strategy`, `StrategyEngine`, `ArchitectureSpec`, `ArchitectureCompiler`, `Topology`, `TopologyArtifact`, `TopologyBuildContext`) |
| [Policy](policy.md) | [`PolicyManager`](policy.md#agloom.PolicyManager), `APPROVAL_INTERRUPT`, `RECONCILIATION_INTERRUPT` |
| [Loop Engineering](loop.md) | Policy and results (`LoopPolicy`, `LoopResult`, `LoopState`, `LoopBudget`, `LoopHistoryEntry`, `LoopObservation`, `LoopEvaluation`, `LoopDecision`); enumerations (`LoopPhase`, `LoopAction`, `LoopTerminationReason`, `ProgressStatus`, `ObjectiveStatus`); extension contracts (`LoopObserver`, `LoopEvaluator`, `AsyncLoopEvaluator`, `LoopController`); built-in components (`DefaultLoopObserver`, `DefaultLoopEvaluator`, `ModelLoopEvaluator`, `LoopAssessment`, `DefaultLoopController`, `IterationFailure`); `behavior_signals`, `LOOP_INTERRUPT` |
| [Capabilities](capabilities.md) | Catalog (`CapabilityDescriptor`, `CapabilityKind`, `CapabilityRegistry`, `InMemoryCapabilityRegistry`); routing (`CapabilityRouter`, `DefaultCapabilityRouter`, `CapabilitySelection`, `CapabilityFilter`, `AllowAllCapabilities`) |
| [A2A](a2a.md) | `AgloomAgentExecutor`, `A2AUser`, `A2AAuthorizer`, [`create_a2a_agent_card`](a2a.md#agloom.a2a.create_a2a_agent_card), [`create_a2a_handler`](a2a.md#agloom.a2a.create_a2a_handler), `invoke_in_process`, `a2a_send_message_tool` |
| [Integrations](integrations.md) | Middleware (`SkillsMiddleware`, `SufficiencyMiddleware`, `ResourceAdmissionMiddleware`, `ToolOutputParsingMiddleware`, `context_middleware`, `behavior_middleware`); routing (`RetrievalLoomCapabilityRouter`); tools (`sandbox_tool`, `SandboxCommand`); and the A2A entry points |
| [Observability](observability.md) | `Observer`, `AgentEvent`, `EventName`, `LoggingObserver`, `OpenTelemetryObserver`, `Telemetry`, `TelemetryConfig`, `LangfuseObserver` |
| [Errors](errors.md) | [`AgloomError`](errors.md#agloom.AgloomError) and its subclasses: configuration (`ConfigurationError`, `PolicyConfigurationError`), execution (`ExecutionPaused`, `HarnessError`, `ExecutionError`, `WorkerTimeoutError`, `CancellationError`, `RecursionLimitError`, `PolicyViolationError`), selection and compilation (`TopologyError`, `TopologySelectionError`, `CompilationError`), capabilities (`CapabilityError`, `CapabilityResolutionError`), and Loop Engineering (`LoopError`, `LoopBudgetExceededError`, `LoopDecisionError`, `LoopEvaluationError`, `LoopStateError`) |

## Stability

- The public API is everything listed in this reference. Do not import from
  private modules.
- Agloom follows Semantic Versioning and keeps one version of each API, with
  no compatibility shims: breaking changes happen only in major releases, and
  each one is listed in the [changelog](../changelog.md).
