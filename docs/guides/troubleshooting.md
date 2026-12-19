# Troubleshooting

This page maps common error messages and surprises to their cause and fix.
Every Agloom exception derives from
[`AgloomError`](../api/errors.md#agloom.AgloomError); see
[Errors](../concepts/errors.md) for the hierarchy, how `invoke` reports
outcomes, and handling patterns.

## Configuration rejected at construction

`AgentConfig` and its sections validate when they are constructed, so
declarative mistakes raise Pydantic's `ValidationError` before `create_agent`
runs.

| Message | Cause | Fix |
| --- | --- | --- |
| `Extra inputs are not permitted` | An unknown field, such as `pattern=` or `checkpointer=` passed directly to `AgentConfig` | Move it to its section: `topology=TopologyConfig(pattern=...)`, `checkpoint=CheckpointConfig(checkpointer=...)`. See [Configuration](../getting-started/configuration.md). |
| `unknown topology '...'` | A `pattern` that is not one of the eight topologies (DIRECT cannot be pinned) | Use a topology name, an allow-list, or `None` for automatic selection |
| `a checkpointer requires an authorizer that validates thread IDs` | `CheckpointConfig(checkpointer=...)` without `authorizer=` | Pass a function that returns `True` only when the caller owns the `thread_id`. See [Human-in-the-loop and resume](human-in-the-loop.md#enable-checkpointing). |
| `interrupt_before and interrupt_after require a checkpointer` | Breakpoints without a checkpointer | Add a checkpointer and an authorizer |
| `interrupt_before and interrupt_after name topology nodes and require one explicit pattern` | Breakpoints without exactly one pinned topology | Pin one topology and use its [node names](human-in-the-loop.md#breakpoint-node-names) |
| `the Hybrid topology requires an explicit composition` or `composition is only valid when Hybrid can be selected` | Hybrid without `composition`, or `composition` without Hybrid | Set both in the same `TopologyConfig` |
| `worker names must be unique`, `pipeline stage names must be unique`, or `reserved worker names cannot be used` | Duplicate worker or stage names, or a worker named like a routing keyword | Rename the workers or stages |
| `LoopPolicy(allow_refresh=True) requires a refresh engine` | Refresh permitted without `AgentConfig(refresh=...)` | Pass a `RefreshEngine`, or disable refresh |
| `LoopPolicy(allow_topology_change=True) requires automatic selection or an allow-list of topologies` | Topology change with a single pinned topology | Use automatic selection or an allow-list such as `pattern=["react", "planner"]` |

Passing keyword arguments to `create_agent` raises `TypeError`; pass one
`AgentConfig`: `create_agent(AgentConfig(model=model, ...))`.

## Configuration errors from `create_agent` and invocations

[`ConfigurationError`](../api/errors.md#agloom.ConfigurationError) (also a
`ValueError`) means the agent's tools, policy, or an invocation input is
inconsistent. Tool and policy problems are raised by `create_agent`; the rest
when the agent runs.

| Message | Cause | Fix |
| --- | --- | --- |
| `tool names must be unique` or `capability ... is already registered` | Two tools, or a tool and a `CapabilityConfig.objects` entry, share a name | Rename one of them |
| `consequential tools are not configured: [...]` | A `consequential=` name is not among the agent's tools or capabilities. With an MCP runtime, only names an MCP tool can have (`server__tool`) are left to the runtime catalog | Add the tool, or fix the name |
| `the policy cannot judge the arguments of ...` | A governed tool without a usable argument schema | Declare arguments with `@tool`, `StructuredTool`, a Pydantic v2 model, or a JSON schema |
| `invalid runtime policy: ...` | The policy file or mapping cannot be loaded | Fix the JSON; unknown keys are rejected. See [Write policies](writing-policies.md#rules-in-json). |
| `this agent uses asynchronous components (...); use ainvoke, ainvoke_loop, astream, or aresume` | A synchronous method on an agent with a component that only runs asynchronously: an MCP runtime, `refresh=` or `feedback=`, an async-only tool, middleware, router, or loop component, or one declared with `async_only` | Use the async methods. Nothing has run yet. |
| `... is asynchronous; use aroute_capabilities` or `the capability is asynchronous; use Agent.aexecute_capability` | `route_capabilities` with an asynchronous router, or `execute_capability` with an async-only capability | Use the async method |
| `A2A SDK clients are asynchronous; use ainvoke or astream` | A tool from `a2a_send_message_tool` called through a synchronous method | Use `ainvoke` or `astream`. See [A2A](../integrations/a2a.md). |
| `checkpoint state requires a configured checkpointer` | `resume`, `get_state`, or `invoke(None, ...)` on an agent without a checkpointer | Configure `CheckpointConfig(checkpointer=..., authorizer=...)` |
| `a non-empty configurable.thread_id is required with a checkpointer` | A checkpointed agent invoked without a thread | Pass `{"configurable": {"thread_id": ...}}` |
| `checkpoint access is not authorized` | The authorizer rejected the `thread_id` | Check that the caller owns the thread; this is the intended protection |
| `the thread has nothing to resume` | `resume` on a thread that is not paused | Resume only after `ExecutionPaused`, or start a new invocation |
| `automatic execution selection requires a chat model that supports structured output` | Automatic selection with a model without structured output | Use a model with tool calling, or pin a topology |
| `ModelLoopEvaluator requires a chat model with structured output` | A multi-iteration loop without a custom evaluator on such a model | Pass `LoopConfig(evaluator=...)` with your own evaluator |
| `input messages may contain only user and assistant messages` | System or tool messages in the input | Put trusted instructions in `system_prompt` |
| `LangfuseObserver needs the langfuse extra` | `LangfuseObserver` without the extra | `pip install "agloom[langfuse]"` |

## Pauses and policy outcomes

| Symptom | Cause | Fix |
| --- | --- | --- |
| [`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused) | The run stopped at an approval, a reconciliation, a tool-call review, a breakpoint, or a loop pause | Inspect `.interrupts`, act, then `agent.resume(ResumeRequest(config=config))`. See [Know the kinds of pauses](human-in-the-loop.md#know-the-kinds-of-pauses). |
| [`PolicyViolationError`](../api/errors.md#agloom.PolicyViolationError) | The policy denied a call; `.tool_name` and `.rule` identify it | Add an allowing rule if the call should be permitted, or use `on_denied="inform_model"`. See [Write policies](writing-policies.md#handle-denials). |
| [`PolicyConfigurationError`](../api/errors.md#agloom.PolicyConfigurationError) | An approval rule matched a tool not declared consequential, no idempotency key could be derived, or a consequential tool returned a graph `Command` | Declare the tool in `consequential=`, fix its key, and return plain results |
| `ApprovalRequired` (agentbarrier) | An approval rule matched and the agent has no checkpointer | Add a checkpointer so approvals pause and resume |
| `ActionOutcomeUnknown` (agentbarrier) | A consequential tool raised and the agent has no checkpointer (or a direct `execute` call) | Check the external system and reconcile the action. See [Failures and reconciliation](../concepts/policies.md#failures-and-reconciliation). |
| A tool is never offered to the model | The policy denies it for every call, or capability routing filtered it out | Check `policy.visible(name)` and `agent.route_capabilities(CapabilityRouteRequest(task=task))`. See [Capabilities](../concepts/capabilities.md). |
| No MCP tools appear | The server was registered without discovery | Register with `refresh=RefreshPolicy(on_register=True)`. See [MCP](../integrations/mcp.md). |

## Limits, cancellation, and loops

| Symptom | Cause | Fix |
| --- | --- | --- |
| [`RecursionLimitError`](../api/errors.md#agloom.RecursionLimitError) | A recursion depth, child, or time limit of `ExecutionLimits` was exhausted; one budget covers the whole invocation | Raise `max_depth`, `max_children`, or `max_execution_time`, or simplify the task. See [Limits and recursion](../concepts/limits.md). |
| [`WorkerTimeoutError`](../api/errors.md#agloom.WorkerTimeoutError) | A Supervisor, Swarm, or Blackboard worker exceeded `ExecutionLimits(worker_timeout=...)` | Raise the timeout, or narrow the worker's scope |
| `ConfigurationError: ExecutionLimits.worker_timeout requires asynchronous execution` | A synchronous API was called with a worker deadline | Use `ainvoke`, `ainvoke_loop`, `astream`, or `aresume`; blocking tools still need their own timeouts |
| `PolicyConfigurationError: provider-native tool ... cannot enforce LoopPolicy.max_tool_calls` | Hosted tools were offered while a finite call limit was configured | Use a local tool to preserve the limit; choose `LoopPolicy(max_tool_calls=None)` only if you intend to run without one |
| [`CancellationError`](../api/errors.md#agloom.CancellationError) | `agent.stop()` was called while the run was active; it cancels every active run of that agent | Cancel single runs by cancelling their `asyncio` task instead. See [Cancel runs](production.md#cancel-runs). |
| [`LoopBudgetExceededError`](../api/errors.md#agloom.LoopBudgetExceededError) | The tool-call budget was exhausted before a tool ran | Raise `LoopPolicy(max_tool_calls=...)` or narrow the task |
| `GraphRecursionError` chained in [`ExecutionError`](../api/errors.md#agloom.ExecutionError) | A LangGraph `recursion_limit` from your run configuration, or an enclosing chain, was reached | Raise `recursion_limit` in the configuration you pass |
| [`TopologySelectionError`](../api/errors.md#agloom.TopologySelectionError) | Task analysis was invalid, or the selected topology cannot run, for example Supervisor without workers | Provide workers or stages, or pin a topology |
| [`CompilationError`](../api/errors.md#agloom.CompilationError) | A topology could not be built, for example a breakpoint naming an unknown node (the message lists the valid nodes) | Use a valid [node name](human-in-the-loop.md#breakpoint-node-names) |
| A loop always runs to its budget | `DefaultLoopEvaluator` completes only on explicit signals | Report `objective_complete`, `validation_passed`, or progress 1.0, or use a domain evaluator. See [Run objective loops](loops.md#choose-how-iterations-are-judged). |
| A loop runs past `max_duration` | Duration is checked when each iteration ends | Set timeouts on the model client and tools |
| `xstructured.ParseError` from `with_structured_output` | The answer had no valid structured block | Pass `repair=model`. See [Structured output](structured-output.md). |

## A2A

| Symptom | Cause | Fix |
| --- | --- | --- |
| `A2A caller must be authenticated` | The caller was not authenticated by your Starlette authentication backend | Mount the handler behind `AuthenticationMiddleware`, or use an authenticated `A2AUser` in process. See [A2A](../integrations/a2a.md). |
| `A2A caller is not authorized` | Your `authorize=` callback did not return exactly `True` | Return `True` for callers that may use the agent |

## Debugging steps

1. Add `ObservabilityConfig(observers=[LoggingObserver()])` to log selection,
   routing, policy outcomes, and loop decisions. See
   [Observability](../concepts/observability.md).
2. Stream with `stream_mode="custom"` to watch Agloom events live, or
   `"messages"` for model tokens. See [Stream output](streaming.md).
3. Use `agent.invoke_loop(...)` to read `state.termination_reason` and the
   last `state.decision.reason` instead of an exception.
4. With a checkpointer, `agent.get_state(config)` shows the thread's state and
   pending interrupts.
5. Reproduce with a scripted chat model and a pinned topology to rule out
   execution selection. See [Test agents](testing.md).
