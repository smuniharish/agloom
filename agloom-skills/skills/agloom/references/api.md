# API reference

Everything below is imported from `agloom`. The complete reference with
docstrings is at <https://agloom.readthedocs.io/en/latest/api/>.

## `create_agent(config)`

`create_agent` takes one `AgentConfig`. Only `model` is required.

```python
from agloom import AgentConfig, LoopConfig, LoopPolicy, TopologyConfig, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        tools=[lookup_order],
        topology=TopologyConfig(pattern=["react", "planner"]),
        loop=LoopConfig(policy=LoopPolicy(max_iterations=3)),
    )
)
```

`AgentConfig` fields:

| Field | Type | Purpose |
|---|---|---|
| `model` | `BaseChatModel` | Any LangChain chat model. Tools need tool calling; automatic selection and the routing topologies need structured output. |
| `tools` | LangChain tools or annotated functions | Tools the agent may call. |
| `system_prompt` | `str` | Trusted instructions for every model call that executes the request (task analysis and loop evaluation use their own). |
| `middleware` | LangChain `AgentMiddleware` list | Applied to every tool-capable agent Agloom builds. |
| `topology` | `TopologyConfig` | Execution selection, workers, and stages. |
| `limits` | `ExecutionLimits` | Recursion, fan-out, worker, and time bounds. |
| `capabilities` | `CapabilityConfig` | Application services, routing, and MCP. |
| `policy` | `PolicyManager` | Governs every tool call. |
| `checkpoint` | `CheckpointConfig` | Persistence, thread authorization, and breakpoints. |
| `loop` | `LoopConfig` | Loop Engineering policy and components. |
| `feedback` | `feedback_manager.FeedbackManager` | Human feedback for loops. Async only. |
| `refresh` | `refresh_engine.RefreshEngine` | Source refresh for loops. Async only. |
| `observability` | `ObservabilityConfig` | Observers and explainability. |

Section fields:

| Section | Field | Type | Purpose |
|---|---|---|---|
| `TopologyConfig` | `pattern` | name, `TopologyName`, or a list of them | Omit for automatic selection; one name forces it; a list is an allow-list. |
| `TopologyConfig` | `composition` | list of 2-4 names | Hybrid children; valid only when Hybrid can be selected, and required when `pattern` names Hybrid. |
| `TopologyConfig` | `workers` | `Sequence[WorkerSpec]` | Specialists for Supervisor, Swarm, and Blackboard. |
| `TopologyConfig` | `stages` | `Sequence[PipelineStage]` | Ordered stages for Pipeline. |
| `TopologyConfig` | `max_reflections` | `int`, 1-5 | Review rounds for Reflection. |
| `TopologyConfig` | `strategy`, `compiler` | `Strategy`, `ArchitectureCompiler` | Extension points for selection and graph compilation. |
| `CapabilityConfig` | `objects` | `Mapping[str, Any]` | Application services exposed as capabilities. |
| `CapabilityConfig` | `registry` | `CapabilityRegistry` | Replaces the in-memory registry. |
| `CapabilityConfig` | `router` | `CapabilityRouter` | Chooses the tools offered per task; see `DefaultCapabilityRouter`. |
| `CapabilityConfig` | `mcp` | `mcp_capability_router.MCPRuntime` | Application-owned MCP runtime. Async only. |
| `CheckpointConfig` | `checkpointer` | LangGraph `BaseCheckpointSaver` | Persistence, memory, pauses, and resume. |
| `CheckpointConfig` | `authorizer` | `Callable[[str], bool]` | Required with a checkpointer; authorizes each thread ID. |
| `CheckpointConfig` | `interrupt_before`, `interrupt_after` | node names | Static breakpoints; need a checkpointer and one explicit `pattern`. |
| `LoopConfig` | `policy` | `LoopPolicy` | Loop Engineering budgets and permissions. |
| `LoopConfig` | `observer`, `evaluator`, `controller` | protocols | Replace the default loop components. |
| `ObservabilityConfig` | `observers` | `Observer` or `Callable[[AgentEvent], object]` | Receive runtime events, for example `Telemetry.observer()`. |
| `ObservabilityConfig` | `explainability` | `agxai.XAIRuntime` | Opt-in evidence, decisions, and explanations. |

All config models are frozen Pydantic models with `extra="forbid"`. Runtime
objects (models, tools, checkpointers, observers) are excluded from
`model_dump()` and `repr`. Declarative contradictions, such as a checkpointer
without an authorizer, breakpoints without one explicit pattern, or an unknown
field, raise Pydantic's `ValidationError` when the config is constructed.
`create_agent()` then raises `ConfigurationError` for tool and policy problems,
such as duplicate tool names or a policy-governed tool whose arguments the
policy cannot judge.

## `Agent`

`Agent` is a LangChain `Runnable`, so it works in LCEL compositions and with
`batch`, `with_config`, and callbacks.

| Method | Returns | Notes |
|---|---|---|
| `invoke(input, config=None, *, context=None)` | `AIMessage` or mapping | Raises `ExecutionPaused` when the run pauses. |
| `ainvoke(...)` | same | Async. |
| `invoke_loop(input, config=None, *, context=None)` | `LoopResult` | `result`, `state`, `interrupts`, `error`, and `.paused`. |
| `ainvoke_loop(...)` | `LoopResult` | Async. |
| `stream(input, config=None, *, stream_mode="updates", subgraphs=False)` | iterator | `"messages"` for tokens, `"custom"` for Agloom events. |
| `astream(...)` | async iterator | Async. |
| `resume(ResumeRequest(config=config, value=True))` | like `invoke` | Answers pending interrupts or continues a stopped thread. |
| `aresume(...)` | same | Async. |
| `get_state(config)`, `aget_state(config)` | LangGraph `StateSnapshot` | Needs a checkpointer and an authorized thread. |
| `stop()` | `None` | Cooperative cancellation; the run raises `CancellationError`. |
| `route_capabilities(CapabilityRouteRequest(task=task))`, `aroute_capabilities(CapabilityRouteRequest(task=task))` | `CapabilitySelection` | The capabilities a task would receive. |
| `execute_capability(CapabilityExecutionRequest(name=name))`, `aexecute_capability(...)` | tool result | Policy-enforced direct execution. |
| `with_structured_output(StructuredOutputConfig(...))` | `Runnable` | Validated output through xstructured. |
| `flush()`, `close()` | `None` | Flush observers; flush and shut the observers down. |

Attributes: `id`, `capabilities`, `policy`, `loop_policy`, `limits`,
`feedback`, `xai`.

## Configuration models

`ExecutionLimits`:

| Field | Default | Range |
|---|---|---|
| `max_depth` | `0` (recursion off) | 0-8 |
| `max_children` | `16` | 1-256 |
| `max_workers` | `4` | 1-32 |
| `max_plan_steps` | `8` | 1-64 |
| `max_handoffs` | `8` | 1-64 |
| `max_execution_time` | `120.0` seconds | up to 3600 |
| `worker_timeout` | `None` (no limit) | seconds per Supervisor, Swarm, or Blackboard worker, up to 3600; requires asynchronous execution |
| `allowed_nested_topologies` | all eight | topologies children may select |

`WorkerSpec(name, description, instructions="")` and
`PipelineStage(name, instruction, transform=None)` describe workers and
stages. Names are 1-80 characters. `FINISH` and `STOP` are reserved worker
names.

`LoopPolicy` is described in [loop-engineering.md](loop-engineering.md).

## Interrupt types

| Constant | Value | Raised for |
|---|---|---|
| `APPROVAL_INTERRUPT` | `"agloom.approval"` | A Policy Manager approval |
| `RECONCILIATION_INTERRUPT` | `"agloom.reconciliation"` | A consequential action with an unknown outcome |
| `LOOP_INTERRUPT` | `"agloom.loop"` | A loop waiting for human intervention |
| `BREAKPOINT_INTERRUPT` | `"agloom.breakpoint"` | A static breakpoint |

## Errors

All errors derive from `AgloomError`.

| Error | Meaning |
|---|---|
| `ConfigurationError` | Tools and policy disagree, an invalid invocation input, or a sync call on an async-only agent. |
| `ExecutionPaused` | The run paused; inspect `.interrupts` and `.thread_id`. |
| `ExecutionError` | The run failed; the cause is chained. |
| `WorkerTimeoutError` | A worker exceeded `ExecutionLimits.worker_timeout`; an `ExecutionError`. |
| `CancellationError` | `stop()` cancelled the run. |
| `TopologySelectionError` | No permitted topology can run the task. |
| `CompilationError` | A topology graph could not be built. |
| `RecursionLimitError` | A depth, child, or time limit was reached. |
| `CapabilityResolutionError` | A capability is unknown, not executable, or async-only, or (with a policy) its tool arguments do not match the schema. |
| `PolicyViolationError` | The policy denied a tool call. |
| `PolicyConfigurationError` | The policy and tools disagree, for example an approval rule on a non-consequential tool. |
| `LoopEvaluationError`, `LoopDecisionError`, `LoopStateError`, `LoopBudgetExceededError` | Loop Engineering failures. |

agentbarrier runtime errors pass through unchanged, for example
`ApprovalRequired` (an approval without a checkpointer),
`ActionOutcomeUnknown` (a consequential action with an unknown outcome when
the agent has no checkpointer, or from direct `execute_capability` calls;
`.action` identifies it), and `ActionInProgress` (a direct call made while the
same action is still running). Other failures are raised as `ExecutionError`
with the cause chained.
