# Errors

Every Agloom exception derives from [`AgloomError`](../api/errors.md#agloom.AgloomError).
LangGraph interrupts and agentbarrier runtime exceptions are never wrapped, so
you handle them with their own types.

## Hierarchy

```text
AgloomError
├── ConfigurationError            (also a ValueError)
│   └── PolicyConfigurationError
├── ExecutionPaused
├── PolicyViolationError
├── HarnessError
│   ├── ExecutionError
│   │   ├── ExecutionTerminated
│   │   └── WorkerTimeoutError
│   └── CancellationError
├── RecursionLimitError
├── TopologyError
│   ├── TopologySelectionError
│   └── CompilationError
├── CapabilityError
│   └── CapabilityResolutionError
└── LoopError
    ├── LoopBudgetExceededError
    ├── LoopDecisionError
    ├── LoopEvaluationError
    └── LoopStateError
```

Invalid declarative configuration, such as an unknown topology pattern in
`TopologyConfig` or interrupts without a checkpointer in `CheckpointConfig`,
is rejected when the config object is created and raises pydantic's
`ValidationError`, not an Agloom error.

## What each error means

| Error | Raised when | Typical response |
|---|---|---|
| [`ConfigurationError`](../api/errors.md#agloom.ConfigurationError) | `create_agent` or an invocation input is invalid, for example duplicate tool names, a governed tool whose arguments the policy cannot judge, an unauthorized thread, or system messages in the input | Fix the configuration or reject the request |
| [`PolicyConfigurationError`](../api/errors.md#agloom.PolicyConfigurationError) | A policy decision cannot be enforced, for example an approval rule for a tool that is not declared consequential, or an idempotency key that a direct `execute` call or a key selector cannot provide | Fix the policy or the `consequential=` mapping |
| [`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused) | `invoke` stopped at an interrupt: an approval, a reconciliation, a tool-call review, a breakpoint, or a loop pause | Inspect `.interrupts`, act, then `agent.resume(ResumeRequest(config=config))` |
| [`PolicyViolationError`](../api/errors.md#agloom.PolicyViolationError) | The policy denied a tool call (`.tool_name`, `.rule`) | Report the denial; do not retry blindly |
| [`ExecutionError`](../api/errors.md#agloom.ExecutionError) | An execution failed, for example because a model or tool raised or a Planner plan was still invalid after its correction round; an original non-Agloom exception is chained as `__cause__` | Inspect the cause; retry transient failures |
| [`ExecutionTerminated`](../api/errors.md#agloom.ExecutionTerminated) | `invoke` ended without completing its objective: a budget, progress, policy, behavior, or explicit stop. `.status` is `partial` (a successful iteration hit a budget or progress limit) or `terminated`; `.result` is the `LoopResult` with the latest answer | Use the partial answer deliberately, raise the budget, or handle the stop |
| [`WorkerTimeoutError`](../api/errors.md#agloom.WorkerTimeoutError) | A Supervisor, Swarm, or Blackboard worker exceeded `ExecutionLimits.worker_timeout`; an `ExecutionError` | Raise the timeout or narrow the worker's task |
| [`CancellationError`](../api/errors.md#agloom.CancellationError) | `agent.stop()` cancelled the run | Treat as an intentional stop |
| [`RecursionLimitError`](../api/errors.md#agloom.RecursionLimitError) | A recursion depth, child, or time limit was exhausted | Raise the limit or simplify the task |
| [`TopologySelectionError`](../api/errors.md#agloom.TopologySelectionError) | Task analysis was invalid, or the selected topology cannot run (for example, no workers) | Configure workers or stages, or pin a topology |
| [`CompilationError`](../api/errors.md#agloom.CompilationError) | A topology graph could not be built, for example an unknown breakpoint node | Fix the topology configuration |
| [`CapabilityResolutionError`](../api/errors.md#agloom.CapabilityResolutionError) | A capability executed from code is not registered or cannot be executed, for example an asynchronous capability called with `execute_capability`, or, under a policy, a tool called with arguments that do not match its schema. Requests for actions that no tool can perform do not raise it: the answer says what cannot be done | Check the name and arguments, or use `aexecute_capability` |
| [`LoopBudgetExceededError`](../api/errors.md#agloom.LoopBudgetExceededError) | The loop's tool-call budget was exhausted before a tool ran | Raise `max_tool_calls` or narrow the task |
| [`LoopDecisionError`](../api/errors.md#agloom.LoopDecisionError), [`LoopEvaluationError`](../api/errors.md#agloom.LoopEvaluationError), [`LoopStateError`](../api/errors.md#agloom.LoopStateError) | A custom loop controller, evaluator, or state transition failed, or a result carried malformed loop signals (`LoopEvaluationError`) | Fix the custom loop component or the signals your topology reports |

## How `invoke` reports outcomes

- A pause raises [`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused) with the pending
  `interrupts` and the `thread_id` to resume.
- A failure raises the original exception when it is an Agloom error or an
  agentbarrier runtime error, such as `ApprovalRequired` (an approval without a
  checkpointer), `ApprovalRejected`, or `ActionOutcomeUnknown`.
- Any other failure raises [`ExecutionError`](../api/errors.md#agloom.ExecutionError) chained to
  the original exception.
- A run that stopped before completing its objective raises
  [`ExecutionTerminated`](../api/errors.md#agloom.ExecutionTerminated). `invoke` returns an answer
  only when the run completed.

A consequential tool that raises leaves its action with an unknown outcome.
With a checkpointer, the run pauses with a
[`RECONCILIATION_INTERRUPT`](../api/policy.md#agloom.RECONCILIATION_INTERRUPT) until an
operator reconciles the action. Without one, the run raises
`ActionOutcomeUnknown`, chained from the tool's exception, and later calls with
the same idempotency key raise it too until the action is reconciled. See
[Failures and reconciliation](policies.md#failures-and-reconciliation).

`invoke_loop` and `ainvoke_loop` do not raise for pauses, stops, or failed
iterations. They return a [`LoopResult`](../api/loop.md#agloom.LoopResult) whose
[`status`](../api/loop.md#agloom.ExecutionStatus) says how the run ended, with
`interrupts`, `error`, and the full loop state, so you can handle those
outcomes as data. Invalid input, unauthorized threads, cancellation, and
failures of custom loop components still raise.

| `status` | Meaning |
|---|---|
| `completed` | The loop completed its objective |
| `partial` | A successful iteration stopped at a budget or progress limit (iterations, duration, tool calls, retries, replans, stagnation, oscillation); `result` is the latest answer |
| `terminated` | An explicit, policy, behavior, or human stop, or a limit reached without a usable answer |
| `failed` | An iteration raised or the controller failed the loop |
| `paused` | The run waits at an interrupt |
| `cancelled` | Never on a result: cancellation raises `CancellationError` and emits `ExecutionCancelled` |

```python
from agloom import LoopInvocationRequest

from agloom import ExecutionStatus

result = agent.invoke_loop(LoopInvocationRequest(input=task, config=config))
match result.status:
    case ExecutionStatus.COMPLETED:
        reply(result.result)
    case ExecutionStatus.PAUSED:
        notify_reviewers(result.interrupts)
    case ExecutionStatus.PARTIAL:
        reply_with_caveat(result.result, result.state.termination_reason)
    case _:
        log_failure(result.error, result.state.termination_reason)
```

## Handling errors

```python
from agentbarrier.errors import RuntimeBarrierError

from agloom import ExecutionPaused, PolicyViolationError

try:
    answer = agent.invoke(task, config)
except ExecutionPaused as paused:
    record_pending(paused.thread_id, paused.interrupts)
except PolicyViolationError as denied:
    reply(f"That action is not permitted ({denied.tool_name}).")
except RuntimeBarrierError as barrier_error:
    escalate(barrier_error)
```

Catch the narrowest type you can act on. Configuration errors indicate a bug
in your setup and should surface during development.
