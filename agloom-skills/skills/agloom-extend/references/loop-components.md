# Loop components

Each loop iteration runs observe, evaluate, decide:

1. The `LoopObserver` turns the iteration's result or error into a
   `LoopObservation`.
2. The `LoopEvaluator` interprets the observation against the objective and
   returns a `LoopEvaluation`.
3. The `LoopController` chooses the next `LoopDecision` within the
   `LoopPolicy` and the `LoopBudget`.

Replace only the step that cannot express the need. Most domain logic belongs
in an evaluator.

## LoopObservation

Built by `DefaultLoopObserver.observe(*, iteration, result, error, topology,
duration, metadata)`. Required: `iteration` (1 or more), `success`,
`result_fingerprint`. A failed observation needs `error_type`; a successful
one must not have it.

Signals an evaluator may set or read: `objective_progress` (0 to 1),
`objective_complete`, `quality`, `validation_passed`, `retryable`,
`refresh_required`, `replan_required`, `human_intervention_required`,
`requested_topology`, `feedback` (strings passed to the next iteration), and
`behavior_signals`. A result can carry them itself as a `loop` mapping, in a
mapping result or an `AIMessage`'s `additional_kwargs`.

The observation is frozen. Use `observation.model_copy(update={...})` to add
signals, as `assets/loop_evaluator_template.py` does.

## LoopEvaluator

```python
class MyEvaluator:
    def evaluate(self, state: LoopState, observation: LoopObservation,
                 policy: LoopPolicy) -> LoopEvaluation: ...

    async def aevaluate(self, state, observation, policy) -> LoopEvaluation: ...  # optional
```

- Delegate to `DefaultLoopEvaluator().evaluate(state, enriched, policy)` after
  adding signals. It tracks progress, stagnation, regression, convergence,
  and consecutive failures.
- Completion needs an explicit signal: `objective_complete=True`,
  `validation_passed=True`, or `objective_progress=1.0`.
- Be deterministic: a resumed loop re-evaluates recorded observations.
- Implement `aevaluate` when the check does I/O. Agloom uses it in async
  runs and `evaluate` in sync runs; both must agree.
- Without a custom evaluator, a policy with more than one iteration uses
  `ModelLoopEvaluator`, one structured model call per iteration.

## LoopEvaluation

Fields: `progress_status`, `objective_status`, `progress`,
`objective_progress`, `objective_complete`, `stagnation`, `regression`,
`convergence`, `quality`, `consecutive_no_progress`, `consecutive_failures`,
`recommended_action`, `feedback`, and a required `reason`.

## LoopController

```python
def decide(self, state, observation, evaluation, policy, budget) -> LoopDecision: ...
```

`LoopDecision(action=LoopAction..., reason=..., next_topology=...,
termination_reason=...)`. `next_topology` is required exactly for
`CHANGE_TOPOLOGY`. Terminal actions need a matching `termination_reason`
(`COMPLETE` a completion reason, `STOP`/`FAIL` a stop reason, `WAIT` and
`HUMAN_INTERVENTION` `human_intervention`); continuing actions take none. The
runner enforces the policy on every decision: forbidden retries, replans,
refreshes, topology changes, or human intervention end the loop with
`policy_violation`, and exhausted budgets end it with the matching limit.
Start from `DefaultLoopController` and override only what differs.

## Testing

- `LoopState(loop_id=..., objective=..., budget=LoopBudget.from_policy(policy))`
  builds a state for unit tests.
- `assets/test_loop_evaluator.py` covers success, failure, feedback,
  determinism, and the async form.
- `python scripts/check_extension.py module:factory` also drives a full loop
  with a scripted model.
