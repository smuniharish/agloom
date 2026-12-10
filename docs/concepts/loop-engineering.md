# Loop Engineering

A run can finish successfully and still miss the objective. Loop
Engineering can check the result of a whole execution, then decide whether
to finish, continue, change approach, or wait for a person. It works with
DIRECT and every topology. Ordinary invocations are one-shot unless you
configure more iterations.

![The inner model/tool loop inside the outer objective loop](../assets/diagrams/inner-outer-loop-light.png#only-light)
![The inner model/tool loop inside the outer objective loop](../assets/diagrams/inner-outer-loop-dark.png#only-dark)

## Choose where to iterate

| If you need to... | Choose... |
| --- | --- |
| Answer a question, look up a value, or apply a known transformation | One-shot execution |
| Review and revise a single draft | [Reflection](topologies.md#reflection) |
| Decompose tasks whose steps need different execution patterns | [Bounded recursion](limits.md#recursion) |
| Meet a checkable objective across attempts | Loop Engineering with a completion criterion and explicit budgets |

## Decide when the objective is met

Choose a check that matches the outcome you want. A validator can confirm
that a report cites its sources; a test suite can confirm that a code change
behaves as expected. Use a model evaluator when the objective needs judgment,
such as whether an explanation addresses a rubric. A model's assessment is
not proof that a test or external action succeeded.

Configure [`LoopConfig`](../api/agent.md#agloom.LoopConfig) with a
[`LoopPolicy`](../api/loop.md#agloom.LoopPolicy). Multi-iteration runs use
a model evaluator when you have not configured an observer or evaluator.
Pass a custom evaluator or an explicit application signal when completion
should depend on verified evidence.

## Adapt within limits

The policy bounds iterations, tool calls, active duration, retries, and
replans. When permitted, the loop can try the same approach again after a
transient failure, replan after a result falls short, refresh stale sources,
or select another allowed topology. Progress checks help stop repeated
attempts that no longer improve the result. Neither a model recommendation
nor a custom controller can override policy and budgets.

Tool-call limits are checked before governed local and MCP calls. The
duration budget does not preempt calls already in progress. Configure
deadlines on the model and external tools. See
[execution limits](limits.md#loop-budgets) for the accounting rules.

## Pauses and resume

With a checkpointer, a run can pause for human input or a policy approval.
Resume the same authorized thread. Waiting for a person does not spend
active-duration budget. Without a checkpointer, an intervention ends the
loop instead of creating a resumable pause.

`agent.stop()` requests cooperative cancellation of every active invocation
on that agent. Blocking code and external effects need their own deadlines
and cleanup. Restart recovery requires a
durable checkpointer; it does not make tool side effects durable or safe to
replay. Use [consequential tool policies](policies.md#execution-guarantees)
for external writes. See [Memory and checkpoints](memory.md) and
[Human-in-the-loop and resume](../guides/human-in-the-loop.md).

## Termination reasons

Use `invoke_loop` or `ainvoke_loop` to inspect the final result, typed
termination reason, and bounded iteration history. Distinguish a satisfied
objective from a budget stop, a request for human intervention, or a failed
execution. A cancellation request raises `CancellationError` when the
runtime reaches a cancellation check; it is not a successful result.

See [Run objective-driven loops](../guides/loops.md) for configuration and
runnable examples, and the [loop API](../api/loop.md) for typed decisions,
signals and extension points.
