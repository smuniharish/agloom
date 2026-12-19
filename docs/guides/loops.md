# Run objective loops

This guide configures [Loop Engineering](../concepts/loop-engineering.md) so
an agent keeps working on a request until its objective is met or a budget
runs out: budgets, evaluators, adaptation, refresh, and human feedback.

**Goal:** an agent that evaluates each result, iterates with feedback, and
stops for a reason you can inspect.

## Prerequisites

- An agent created with `create_agent(AgentConfig(...))`. By default every
  agent runs one iteration (`LoopPolicy(max_iterations=1)`), which adds no
  model calls.
- For the default model judge, a chat model with structured-output support.
- For human intervention, a checkpointer; for refresh, a
  [refresh-engine](https://pypi.org/project/refresh-engine/) `RefreshEngine`;
  for asynchronous feedback, a
  [feedback-manager](https://pypi.org/project/feedback-manager/)
  `FeedbackManager`.

## Set the loop policy and budgets

```python
from agloom import AgentConfig, LoopConfig, LoopInvocationRequest, LoopPolicy, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        loop=LoopConfig(
            policy=LoopPolicy(
                max_iterations=4,
                max_duration=120,
                max_tool_calls=40,
                allow_retry=True,
                max_retries=1,
                allow_replan=True,
                max_replans=1,
            )
        ),
    )
)
result = agent.invoke_loop(
    LoopInvocationRequest(
        input="Summarize the delivery status of orders A-1001 and A-1002 for the customer."
    )
)
print(result.result.content)
print(result.state.iteration, result.state.termination_reason)
for entry in result.state.history:
    print(entry.observation.iteration, entry.decision.action, entry.decision.reason)
```

`invoke` and `ainvoke` return only the answer. `invoke_loop` and
`ainvoke_loop` return a [`LoopResult`](../api/loop.md#agloom.LoopResult): the
answer in `result`, the typed [`LoopState`](../api/loop.md#agloom.LoopState)
in `state` (phase, iteration, budget usage, objective and progress status,
bounded history, termination reason), any pending `interrupts`, and the
`error` of a failed run. Pauses are returned as data (`result.paused`) instead
of raising `ExecutionPaused`.

Budget fields: `max_iterations`, `max_duration` (seconds, checked when each
iteration ends), and `max_tool_calls` (checked before each local or MCP tool
runs; raises [`LoopBudgetExceededError`](../api/errors.md#agloom.LoopBudgetExceededError)).
Use `max_tool_calls=None` only when you want usage accounting without a limit.
See [Limits and recursion](../concepts/limits.md) for how they combine with
`ExecutionLimits`.

## Choose how iterations are judged

**Model judge.** Multi-iteration policies without a custom evaluator use a
[`ModelLoopEvaluator`](../api/loop.md#agloom.ModelLoopEvaluator). Give it
trusted success criteria; it only recommends actions your `LoopPolicy`
allows, and explicit signals from your application take precedence over its
assessment:

```python
from agloom import ModelLoopEvaluator

loop = LoopConfig(
    policy=LoopPolicy(max_iterations=3),
    evaluator=ModelLoopEvaluator(
        model, criteria="Mention every order id and its delivery date."
    ),
)
```

**Domain evaluator.** When the objective is checkable in code, check it there.
Report progress and feedback on the observation and let
[`DefaultLoopEvaluator`](../api/loop.md#agloom.DefaultLoopEvaluator) apply the
deterministic rules:

```python
from agloom import DefaultLoopEvaluator


class RequiredFacts:
    """Complete when the answer mentions every required fact."""

    def __init__(self, *facts: str) -> None:
        self.facts = facts
        self.rules = DefaultLoopEvaluator()

    def evaluate(self, state, observation, policy):
        text = observation.result.text if observation.result is not None else ""
        missing = [fact for fact in self.facts if fact.casefold() not in text.casefold()]
        enriched = observation.model_copy(
            update={
                "objective_progress": 1 - len(missing) / len(self.facts),
                "feedback": tuple(f"Include {fact}." for fact in missing),
            }
        )
        return self.rules.evaluate(state, enriched, policy)


agent = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        loop=LoopConfig(
            policy=LoopPolicy(max_iterations=3),
            evaluator=RequiredFacts("A-1001", "A-1002", "8 October"),
        ),
    )
)
```

Progress of 1.0 completes the loop with `objective_satisfied`; the feedback of
an incomplete iteration reaches the next iteration as data. Implement
`aevaluate` as well (see
[`AsyncLoopEvaluator`](../api/loop.md#agloom.AsyncLoopEvaluator)) when your
check does I/O. `DefaultLoopEvaluator` on its own completes only on explicit
signals (`objective_complete`, `validation_passed`, or progress 1.0), so pair
it with a domain check.

## Allow adaptation

| Adaptation | Enable with | Triggered by |
| --- | --- | --- |
| Retry | `allow_retry=True`, `max_retries=n` | A failed iteration, or an evaluator recommending `retry` |
| Replan | `allow_replan=True`, `max_replans=n` | An evaluator recommending `replan`, a `replan_required` signal, or stagnation |
| Refresh | `allow_refresh=True` and `AgentConfig(refresh=...)` | An evaluator recommending `refresh`, a `refresh_required` signal, or stagnation |
| Topology change | `allow_topology_change=True` | A `requested_topology` signal |
| Human intervention | `allow_human_intervention=True` and a checkpointer | An evaluator, a signal, a behavioral intervention, or stagnation |

`AgentConfig` rejects `allow_refresh=True` without a refresh engine, and
`allow_topology_change=True` with a single explicit `pattern`, with Pydantic's
`ValidationError`. Topology change needs automatic selection or an allow-list,
and only listed topologies can be requested.

### Refresh stale sources

```python
from agloom import LoopInvocationRequest

from refresh_engine import RefreshEngine, RefreshEngineConfig

agent = create_agent(
    AgentConfig(
        model=model,
        tools=[search_docs],
        loop=LoopConfig(policy=LoopPolicy(max_iterations=3, allow_refresh=True)),
        refresh=RefreshEngine(RefreshEngineConfig(source=source, operation=operation)),
    )
)
result = await agent.ainvoke_loop(LoopInvocationRequest(input="Answer from the latest pricing documents."))
```

With Refresh Engine 3, `operation` is an async callable that takes one
`RefreshOperationContext`, which contains the resource, snapshot, planned
action, and request. When the loop decides to refresh, it runs the engine
before the next iteration and emits `LoopRefreshed`. Agents with `refresh=`
must use the async API.

## Bring humans in

With a checkpointer and `allow_human_intervention=True`, the loop can pause
for a person and continue with their feedback:

```python
from agloom import ResumeRequest

from agloom import ExecutionPaused

config = {"configurable": {"thread_id": "report-7"}}
try:
    agent.invoke("Draft the quarterly risk report.", config)
except ExecutionPaused:
    answer = agent.resume(ResumeRequest(config=config, value="Use the Q3 figures and add a mitigation table."))
```

The resume value becomes standing feedback for this and every later iteration
(the latest 10 notes, up to 2,000 characters each). For feedback that arrives
while work continues, pass a `FeedbackManager` as `AgentConfig(feedback=...)`
and use the async API; feedback submitted for the thread applies to every
later iteration in the same way.

## Persist long-running loops

With a checkpointer, every iteration is checkpointed. A paused run resumes
where it stopped, and a run interrupted by a crash continues with
`agent.resume(ResumeRequest(config=config))` (or `agent.invoke_loop(LoopInvocationRequest(input=None, config=config))`) without
repeating completed iterations. See [Human-in-the-loop and
resume](human-in-the-loop.md#resume).

## Expected result

`result.state.termination_reason` tells you why the loop ended, and
`result.state.history` records each iteration's observation, evaluation, and
decision. Common reasons:

| Reason | Meaning |
| --- | --- |
| `one_shot_complete` | The default single iteration finished |
| `objective_satisfied`, `validated`, `converged` | The objective was met |
| `iteration_limit`, `timeout`, `tool_call_limit`, `retry_limit`, `replan_limit` | A budget ran out |
| `stagnation`, `oscillation` | Iterations stopped making progress |
| `human_intervention`, `behavior_intervention`, `policy_violation`, `explicit_stop`, `execution_failed` | The loop was stopped |

Loop events (`LoopStarted`, `LoopIterationStarted`, `LoopIterationCompleted`,
`LoopRefreshed`, `LoopPaused`, `LoopCompleted`, `LoopTerminated`) reach your
observers and the `custom` stream mode; see
[Observability](../concepts/observability.md).

## Troubleshooting loops

| Symptom | What to do |
| --- | --- |
| The loop never completes | Give the evaluator a checkable objective: `criteria=`, a domain evaluator, or explicit signals |
| Iterations repeat the same result | Stagnation ends the loop after `stagnation_threshold` iterations; enable replan or improve feedback |
| Approaches alternate without progress | Oscillation detection stops the loop; keep topology change disabled unless needed |
| Too many retries | Retry only transient failures; lower `max_retries` |
| A run exceeds `max_duration` | Duration is checked between iterations; set timeouts on the model client and tools, and use `agent.stop()` to cancel |
| A long history | `history_limit` bounds the retained entries; it cannot be smaller than `oscillation_window` |

## Examples

| Example | Shows |
| --- | --- |
| `examples/25_loop_automatic_completion.py` | The one-shot default |
| `examples/26_loop_multi_iteration.py` | Several evaluated iterations |
| `examples/27_loop_progress.py` | Objective progress signals |
| `examples/28_loop_retry.py` | Retrying failed iterations |
| `examples/29_loop_replan.py` | Replanning |
| `examples/30_loop_refresh.py` | Refreshing sources |
| `examples/31_loop_stagnation.py` | Stagnation detection |
| `examples/32_loop_budget.py` | Budgets |
| `examples/33_loop_human_intervention.py` | Pausing for a human |
| `examples/34_loop_checkpoint_resume.py` | Checkpointed iterations |
| `examples/35_loop_recursive.py` | Loops around recursive execution |
| `examples/36_loop_topology_adaptation.py` | Changing topology between iterations |
| `examples/37_loop_feedback.py` | Human and evaluator feedback |
| `examples/38_loop_context.py` | The context carried between iterations |
| `examples/39_loop_long_running.py` | In-process progress and cooperative cancellation |

See [Examples](../examples/index.md) for how to run them.

## Related

- [Loop Engineering](../concepts/loop-engineering.md): evaluators, decisions, signals, and termination.
- [Limits and recursion](../concepts/limits.md): budgets and execution limits.
- [Loop Engineering API](../api/loop.md).
