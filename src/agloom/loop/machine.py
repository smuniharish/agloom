"""Pure, deterministic Loop Engineering transitions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agloom.errors import LoopDecisionError, LoopEvaluationError, LoopStateError
from agloom.loop.contracts import LoopController, LoopObserver
from agloom.loop.models import (
    LoopAction,
    LoopBudget,
    LoopDecision,
    LoopEvaluation,
    LoopHistoryEntry,
    LoopObservation,
    LoopPhase,
    LoopPolicy,
    LoopState,
    LoopTerminationReason,
    ObjectiveStatus,
)
from agloom.models import TopologyName

_TERMINAL_PHASES = {
    LoopAction.COMPLETE: LoopPhase.COMPLETED,
    LoopAction.STOP: LoopPhase.TERMINATED,
    LoopAction.FAIL: LoopPhase.FAILED,
    LoopAction.WAIT: LoopPhase.WAITING,
    LoopAction.HUMAN_INTERVENTION: LoopPhase.WAITING,
}
PAUSE_ACTIONS = frozenset({LoopAction.WAIT, LoopAction.HUMAN_INTERVENTION})
_CONTINUING = frozenset(LoopAction) - frozenset(_TERMINAL_PHASES)
_APPROVAL_ERRORS = frozenset({"ApprovalRequired"})


class IterationFailure(Exception):
    """Describes an iteration failure whose original exception is unavailable.

    Attributes:
        error_type: Name of the original exception type.
    """

    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type


class LoopMachine:
    """Observe, decide, and record transitions for one loop policy."""

    def __init__(
        self, policy: LoopPolicy, observer: LoopObserver, controller: LoopController
    ) -> None:
        self.policy = policy
        self.observer = observer
        self.controller = controller

    def start(self, objective: str, loop_id: str) -> LoopState:
        """Return the initial state of a loop."""
        return LoopState(
            loop_id=loop_id,
            objective=objective,
            budget=LoopBudget.from_policy(self.policy),
        )

    def begin(self, state: LoopState, action: LoopAction) -> LoopState:
        """Account for one new iteration.

        Raises:
            LoopStateError: If the iteration would exceed the iteration budget.
        """
        budget = state.budget.model_copy(
            update={
                "iterations": state.budget.iterations + 1,
                "retries": state.budget.retries + int(action is LoopAction.RETRY),
                "replans": state.budget.replans + int(action is LoopAction.REPLAN),
            }
        )
        if budget.iterations > budget.max_iterations:
            raise LoopStateError(
                "the controller requested an iteration beyond the budget"
            )
        return state.model_copy(
            update={
                "phase": LoopPhase.EXECUTING,
                "iteration": budget.iterations,
                "budget": budget,
            }
        )

    def observe(
        self, state: LoopState, outcome: Mapping[str, Any], error: BaseException | None
    ) -> LoopObservation:
        """Return the observation of the current iteration."""
        if error is None and outcome.get("error_type"):
            error = IterationFailure(
                outcome["error_type"], outcome.get("error_message") or ""
            )
        topology = outcome.get("topology")
        return self.observer.observe(
            iteration=state.iteration,
            result=outcome.get("result"),
            error=error,
            topology=TopologyName(topology) if topology else None,
            duration=float(outcome.get("duration", 0.0)),
            metadata={
                "tool_calls": int(outcome.get("tool_calls", 0)),
                "behavior_signals": list(outcome.get("behavior_signals") or ()),
            },
        )

    def decide(
        self,
        state: LoopState,
        observation: LoopObservation,
        evaluation: LoopEvaluation,
        *,
        evaluation_duration: float = 0.0,
    ) -> tuple[LoopState, LoopDecision]:
        """Ask the controller for a decision and record the iteration.

        Raises:
            LoopDecisionError: If the controller fails or returns no decision.
        """
        budget = state.budget.model_copy(
            update={
                "elapsed": state.budget.elapsed
                + observation.duration
                + evaluation_duration,
                "tool_calls": state.budget.tool_calls + observation.tool_calls,
            }
        )
        try:
            decision = self.controller.decide(
                state, observation, evaluation, self.policy, budget
            )
        except Exception as error:
            raise LoopDecisionError(
                f"the loop controller failed at iteration {state.iteration}"
            ) from error
        if not isinstance(decision, LoopDecision):
            raise LoopDecisionError("the loop controller returned no LoopDecision")
        _require_consistent(observation, evaluation)
        decision = enforce_policy(decision, observation, self.policy, budget)
        entry = LoopHistoryEntry(
            observation=observation.model_copy(update={"result": None}),
            evaluation=evaluation,
            decision=decision,
        )
        recorded = state.model_copy(
            update={
                "phase": LoopPhase.EVALUATING,
                "budget": budget,
                "history": (*state.history, entry)[-self.policy.history_limit :],
                "evaluation": evaluation,
                "decision": decision,
                "objective_status": evaluation.objective_status,
                "progress_status": evaluation.progress_status,
                # Only a successful iteration measures progress; a failure keeps
                # the last successful baseline.
                "progress": (
                    evaluation.objective_progress
                    if observation.success and evaluation.objective_progress is not None
                    else state.progress
                ),
                "active_topology": observation.topology or state.active_topology,
            }
        )
        return recorded, decision

    @staticmethod
    def terminate(state: LoopState, decision: LoopDecision) -> LoopState:
        """Return the terminal state for a terminal decision.

        Raises:
            LoopStateError: If the decision continues the loop.
        """
        phase = _TERMINAL_PHASES.get(decision.action)
        if phase is None:
            raise LoopStateError(
                f"{decision.action.value} continues the loop and cannot terminate it"
            )
        return state.model_copy(
            update={"phase": phase, "termination_reason": decision.termination_reason}
        )


def is_terminal(decision: LoopDecision) -> bool:
    """Return whether a decision ends iteration (pauses included)."""
    return decision.action in _TERMINAL_PHASES


def enforce_policy(
    decision: LoopDecision,
    observation: LoopObservation,
    policy: LoopPolicy,
    budget: LoopBudget,
) -> LoopDecision:
    """Return the decision, or a STOP when it exceeds the policy or a budget.

    Every controller, including custom ones, is held to the same `LoopPolicy`:
    a forbidden adaptation, or a continuation past the retry, replan,
    duration, or tool-call budget, ends the loop with a typed termination
    reason instead of running. A continuation past `max_iterations` raises
    `LoopStateError` when the next iteration begins. Refreshes have no budget
    of their own; each one is an iteration, so `max_iterations` bounds them.
    """
    action = decision.action
    if action in PAUSE_ACTIONS:
        # Policy approvals pause the loop whatever the loop policy says: the
        # PolicyManager, not the loop, decided that a human must approve.
        approval = not observation.success and observation.error_type in (
            _APPROVAL_ERRORS
        )
        if policy.allow_human_intervention or approval:
            return decision
        return _policy_stop(decision, "human intervention")
    if action not in _CONTINUING:
        return decision
    if action is LoopAction.RETRY:
        if not policy.allow_retry:
            return _policy_stop(decision, "retry")
        if budget.retries >= budget.max_retries:
            return _stop(decision, LoopTerminationReason.RETRY_LIMIT, "retry")
    elif action is LoopAction.REPLAN:
        if not policy.allow_replan:
            return _policy_stop(decision, "replan")
        if budget.replans >= budget.max_replans:
            return _stop(decision, LoopTerminationReason.REPLAN_LIMIT, "replan")
    elif action is LoopAction.REFRESH and not policy.allow_refresh:
        return _policy_stop(decision, "refresh")
    elif action is LoopAction.CHANGE_TOPOLOGY and not policy.allow_topology_change:
        return _policy_stop(decision, "topology change")
    # Iterating beyond `max_iterations` is rejected by `LoopMachine.begin` with
    # a LoopStateError before any further work starts.
    if budget.elapsed >= budget.max_duration:
        return _stop(decision, LoopTerminationReason.TIMEOUT, "duration")
    if budget.max_tool_calls is not None and budget.tool_calls > budget.max_tool_calls:
        return _stop(decision, LoopTerminationReason.TOOL_CALL_LIMIT, "tool-call")
    return decision


def _policy_stop(decision: LoopDecision, adaptation: str) -> LoopDecision:
    return LoopDecision(
        action=LoopAction.STOP,
        reason=f"{adaptation} is not permitted by the loop policy "
        f"(the controller chose {decision.action.value})",
        termination_reason=LoopTerminationReason.POLICY_VIOLATION,
    )


def _stop(
    decision: LoopDecision, reason: LoopTerminationReason, budget: str
) -> LoopDecision:
    return LoopDecision(
        action=LoopAction.STOP,
        reason=f"the {budget} budget is exhausted "
        f"(the controller chose {decision.action.value})",
        termination_reason=reason,
    )


def _require_consistent(
    observation: LoopObservation, evaluation: LoopEvaluation
) -> None:
    """Reject an evaluation that claims success-only results for a failed iteration.

    Raises:
        LoopEvaluationError: If a failed iteration is evaluated as complete,
            as progress, or with measured objective progress.
    """
    if observation.success:
        return
    if (
        evaluation.objective_complete
        or evaluation.progress
        or evaluation.convergence
        or evaluation.objective_progress is not None
        or evaluation.objective_status is ObjectiveStatus.SATISFIED
    ):
        raise LoopEvaluationError(
            f"the evaluation of failed iteration {observation.iteration} reports "
            "progress or completion"
        )
