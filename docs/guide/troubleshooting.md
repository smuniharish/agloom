# Troubleshooting

Common errors and surprises, what causes them, and how to fix them. Every
Agloom exception derives from [`AgloomError`](../api/errors.md#agloom.AgloomError);
see [Errors](concepts/errors.md) for the full hierarchy and how `invoke`
reports outcomes.

## Invalid configuration

[`AgentConfig`](../api/agent.md#agloom.AgentConfig) and its sections are
validated when they are constructed, so declarative mistakes raise Pydantic's
`ValidationError` before `create_agent` runs.

| Message | Cause | Fix |
| --- | --- | --- |
| `create_agent() got an unexpected keyword argument ...` | Keyword arguments passed to `create_agent` | Pass one `AgentConfig`: `create_agent(AgentConfig(model=model, ...))`. See [Configuration](../getting-started/configuration.md). |
| `Extra inputs are not permitted` | An unknown field, such as `pattern=` or `checkpointer=` passed directly to `AgentConfig` | Move it to its section, for example `topology=TopologyConfig(pattern=...)` or `checkpoint=CheckpointConfig(checkpointer=...)`. |
| `a checkpointer requires an authorizer that validates thread IDs` | `CheckpointConfig(checkpointer=...)` without `authorizer=` | Pass a function that returns `True` only when the caller owns the `thread_id`. See [Enable checkpointing](how-to/human-in-the-loop.md#enable-checkpointing). |
| `interrupt_before and interrupt_after require a checkpointer` | Breakpoints without a checkpointer | Add a checkpointer and an authorizer to the `CheckpointConfig`. |
| `interrupt_before and interrupt_after name topology nodes and require one explicit pattern` | Breakpoints without exactly one pinned topology | Pin one topology with `TopologyConfig(pattern=...)` and use its node names from [Topologies](concepts/topologies.md). |
| `the Hybrid topology requires an explicit composition` or `composition is only valid when Hybrid can be selected` | `pattern` allows Hybrid without `composition`, or `composition` without Hybrid | Set both in the same `TopologyConfig`. |
| `LoopPolicy(allow_refresh=True) requires a refresh engine` | A loop policy that permits refresh on an agent without `refresh=` | Pass a `RefreshEngine` as `AgentConfig(refresh=...)`, or disable refresh. |
| `LoopPolicy(allow_topology_change=True) requires automatic selection or an allow-list of topologies` | Topology change with a single pinned topology | Use automatic selection or an allow-list such as `TopologyConfig(pattern=["react", "planner"])`. |

## Configuration errors

[`ConfigurationError`](../api/errors.md#agloom.ConfigurationError) (also a
`ValueError`) means the agent's configuration or an invocation input is
invalid. Tool and policy problems are raised by `create_agent`, so they
surface during development; the rest are raised when the agent runs.

| Message | Cause | Fix |
| --- | --- | --- |
| `this agent uses asynchronous integrations (mcp, refresh, feedback); use ainvoke, ainvoke_loop, astream, or aresume` | A synchronous `invoke`, `invoke_loop`, `stream`, or `resume` on an agent created with `CapabilityConfig(mcp=...)`, `feedback=`, or `refresh=` | Use the asynchronous methods. |
| `A2A SDK clients are asynchronous; use ainvoke or astream` | A tool from `a2a_send_message_tool` called through a synchronous method | Run the agent with `ainvoke` or `astream`. See [Calling a remote agent](concepts/a2a.md#calling-a-remote-agent). |
| `checkpoint state requires a configured checkpointer` | `resume`, `aresume`, `get_state`, or `aget_state` on an agent without a checkpointer | Create the agent with `CheckpointConfig(checkpointer=..., authorizer=...)`; only checkpointed runs can pause and resume. |
| `a non-empty configurable.thread_id is required with a checkpointer` | A checkpointed agent invoked without `{"configurable": {"thread_id": ...}}` | Pass a thread ID in the run configuration. |
| `checkpoint access is not authorized` | The checkpoint `authorizer` rejected the `thread_id` | Check that the caller owns the thread; this is the intended protection between callers. |
| `the thread has nothing to resume` | `resume` on a thread that is not paused | Resume only after [`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused), or start a new invocation. |
| `automatic execution selection requires a chat model that supports structured output` | Automatic selection with a model that cannot produce structured output | Use a model with tool calling, or pin a topology with `TopologyConfig(pattern=...)`. |
| `ModelLoopEvaluator requires a chat model with structured output` | A multi-iteration loop without a custom evaluator on such a model | Pass `LoopConfig(evaluator=DefaultLoopEvaluator())` or your own evaluator. |
| `input messages may contain only user and assistant messages` | System messages (or tool messages) in the input | Put trusted instructions in `system_prompt`. |
| `the policy cannot judge the arguments of ...` | A governed tool without a usable argument schema | Declare the arguments with a Pydantic v2 model or a JSON schema, for example with `@tool` or `StructuredTool`. |
| `tool names must be unique` or `capability ... is already registered` | Two tools, or a tool and a `CapabilityConfig.objects` entry, share a name | Rename one of them. |
| `consequential tools are not configured: [...]` | A `consequential=` tool of the policy is not among the agent's tools or capabilities, and no MCP runtime is set | Add the tool, or fix the name in `consequential=`. |
| `LangfuseObserver needs the langfuse extra` | `LangfuseObserver` without the extra installed | `pip install "agloom[langfuse]"`. |

## Policy outcomes

| Symptom | Cause | Fix |
| --- | --- | --- |
| [`PolicyViolationError`](../api/errors.md#agloom.PolicyViolationError) | The policy denied a tool call; `.tool_name` and `.rule` say which call and rule | Report the denial rather than retrying it. Add an allowing rule if the call should be permitted. See [Denials](concepts/policies.md#denials). |
| [`PolicyConfigurationError`](../api/errors.md#agloom.PolicyConfigurationError) | An approval rule for a tool that is not declared consequential, an idempotency key that cannot be provided, or a consequential tool that returned a graph `Command` | Declare the tool in `consequential=`, fix its key, and return plain results. |
| `ApprovalRequired` (agentbarrier) | An approval rule matched, and the agent has no checkpointer | Add a checkpointer so approvals pause and resume. |
| [`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused) | The run stopped at an approval, a reconciliation, a tool-call review, a breakpoint, or a loop pause | Inspect `.interrupts`, act, then call `agent.resume(config)`. See [Kinds of pauses](how-to/human-in-the-loop.md#kinds-of-pauses). |
| `ActionOutcomeUnknown` (agentbarrier) | A consequential tool raised and the agent has no checkpointer | Check the external system and reconcile the action. See [Failures and reconciliation](concepts/policies.md#failures-and-reconciliation). |
| A tool is never offered to the model | The policy denies it for every call, or capability routing filtered it out | Check the rules, and call `agent.route_capabilities(task)` to see the selection. See [Routing](concepts/capabilities.md#routing). |
| No MCP tools appear | The server was registered without discovery | Register it with `refresh=RefreshPolicy(on_register=True)`. See [MCP servers](concepts/capabilities.md#mcp-servers). |

## Limits and loops

| Symptom | Cause | Fix |
| --- | --- | --- |
| [`RecursionLimitError`](../api/errors.md#agloom.RecursionLimitError) | An `ExecutionLimits` depth, child, or time limit was exhausted; one budget covers the whole invocation | Raise `max_depth`, `max_children`, or `max_execution_time`, or simplify the task. See [Recursion](concepts/limits.md#recursion). |
| `GraphRecursionError` chained in [`ExecutionError`](../api/errors.md#agloom.ExecutionError) | A LangGraph `recursion_limit` set in the run configuration, or inherited from an enclosing chain, was reached | Raise `recursion_limit` in the configuration you pass. See [Execution limits and recursion](concepts/limits.md). |
| [`LoopBudgetExceededError`](../api/errors.md#agloom.LoopBudgetExceededError) | The loop's tool-call budget was exhausted before a tool ran | Raise `max_tool_calls` or narrow the task. See [Loop budgets](concepts/limits.md#loop-budgets). |
| [`TopologySelectionError`](../api/errors.md#agloom.TopologySelectionError) | Task analysis was invalid, or the selected topology cannot run, for example Supervisor without workers | Provide workers or stages, or pin a topology. |
| [`CompilationError`](../api/errors.md#agloom.CompilationError) | A topology graph could not be built, for example an unknown breakpoint node | Fix the topology configuration. |
| A loop always runs to its budget | `DefaultLoopEvaluator` completes only on explicit signals | Report `objective_complete`, `validation_passed`, or `objective_progress == 1.0`, or use a domain evaluator. See [Evaluators](concepts/loop-engineering.md#evaluators). |
| A loop runs past `max_duration` | The duration is checked when each iteration ends | Set timeouts on the model client and tools, and call `agent.stop()` to cancel. |

## A2A

| Symptom | Cause | Fix |
| --- | --- | --- |
| `A2A caller must be authenticated` | The executor fails closed: the caller was not authenticated by your Starlette authentication backend | Mount the handler behind `AuthenticationMiddleware`, or use an authenticated `A2AUser` for in-process dispatch. Use `allow_anonymous=True` only for trusted, private deployments. See [Authentication and authorization](concepts/a2a.md#authentication-and-authorization). |
| `A2A caller is not authorized` | Your `authorize=` callback did not return exactly `True` | Return `True` for callers that may use the agent. |
| `ConfigurationError` when creating the handler | The policy is not the `PolicyManager` configured on the agent, or push notifications were advertised without both `push_config_store=` and `push_sender=` | Pass the agent's own policy, and both push components. See [Push notifications](concepts/a2a.md#push-notifications). |

## Debugging steps

1. Add `ObservabilityConfig(observers=[LoggingObserver()])` to log routing, selection, policy
   outcomes, and loop decisions. See [Observability](concepts/observability.md).
2. Stream with `stream_mode="custom"` to watch Agloom events live, or
   `"messages"` for model tokens. See [Streaming](how-to/streaming.md).
3. Reproduce with a scripted chat model and an explicit `TopologyConfig(pattern=...)` to rule out
   selection. See [Testing agents](how-to/testing.md).
4. With a checkpointer, `agent.get_state(config)` shows the thread's state,
   including the loop state.
