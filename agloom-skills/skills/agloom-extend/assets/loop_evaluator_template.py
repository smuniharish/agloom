"""Template: a deterministic Loop Engineering evaluator for a checkable objective.

Replace the required-facts check with your own domain check (a validator, a
test run, a schema). Report progress and feedback on the observation, and let
`DefaultLoopEvaluator` apply the deterministic rules: progress 1.0 completes
the loop, and feedback reaches the next iteration as data.
"""

from __future__ import annotations

from agloom import (
    DefaultLoopEvaluator,
    LoopEvaluation,
    LoopObservation,
    LoopPolicy,
    LoopState,
)


class RequiredFactsEvaluator:
    """Complete when the answer mentions every required fact."""

    def __init__(self, *facts: str) -> None:
        if not facts:
            raise ValueError("name at least one required fact")
        self.facts = facts
        self.rules = DefaultLoopEvaluator()

    def evaluate(
        self, state: LoopState, observation: LoopObservation, policy: LoopPolicy
    ) -> LoopEvaluation:
        """Score the answer by the share of required facts it mentions."""
        if not observation.success:
            return self.rules.evaluate(state, observation, policy)
        result = observation.result
        text = getattr(result, "text", None) or str(result or "")
        missing = [
            fact for fact in self.facts if fact.casefold() not in text.casefold()
        ]
        enriched = observation.model_copy(
            update={
                "objective_progress": 1 - len(missing) / len(self.facts),
                "feedback": tuple(f"Include {fact}." for fact in missing),
            }
        )
        return self.rules.evaluate(state, enriched, policy)

    async def aevaluate(
        self, state: LoopState, observation: LoopObservation, policy: LoopPolicy
    ) -> LoopEvaluation:
        """Asynchronous form; replace when the check does I/O."""
        return self.evaluate(state, observation, policy)


def order_status_evaluator() -> RequiredFactsEvaluator:
    """Factory for `scripts/check_extension.py`; name your own required facts."""
    return RequiredFactsEvaluator("A-1001", "A-1002", "8 October")
