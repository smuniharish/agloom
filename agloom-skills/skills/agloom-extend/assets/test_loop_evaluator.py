"""Tests for the loop evaluator template; keep them when you adapt it."""

from __future__ import annotations

import pytest
from loop_evaluator_template import RequiredFactsEvaluator
from scripted_model import ScriptedChatModel

from agloom import (
    AgentConfig,
    LoopConfig,
    LoopInvocationRequest,
    LoopPolicy,
    LoopTerminationReason,
    TopologyConfig,
    create_agent,
)

PARTIAL = "Order A-1001 shipped yesterday."
COMPLETE = "Order A-1001 shipped yesterday; A-1002 arrives on 8 October."


def agent_for(model: ScriptedChatModel, iterations: int = 3):
    return create_agent(
        AgentConfig(
            model=model,
            topology=TopologyConfig(pattern="react"),
            loop=LoopConfig(
                policy=LoopPolicy(max_iterations=iterations),
                evaluator=RequiredFactsEvaluator("A-1001", "A-1002", "8 October"),
            ),
        )
    )


def test_a_complete_answer_satisfies_the_objective_at_once() -> None:
    state = (
        agent_for(ScriptedChatModel(queue=[COMPLETE]))
        .invoke_loop(LoopInvocationRequest(input="Status?"))
        .state
    )

    assert state.iteration == 1
    assert state.termination_reason is LoopTerminationReason.OBJECTIVE_SATISFIED


def test_missing_facts_are_fed_back_to_the_next_iteration() -> None:
    model = ScriptedChatModel(queue=[PARTIAL, COMPLETE])

    state = agent_for(model).invoke_loop(LoopInvocationRequest(input="Status?")).state

    assert state.iteration == 2
    assert state.termination_reason is LoopTerminationReason.OBJECTIVE_SATISFIED
    assert "Include A-1002." in model.prompts[-1]


def test_partial_progress_is_reported() -> None:
    state = (
        agent_for(ScriptedChatModel(queue=[PARTIAL]), 1)
        .invoke_loop(LoopInvocationRequest(input="Status?"))
        .state
    )

    assert state.history[0].evaluation.objective_progress == pytest.approx(1 / 3)
    assert state.termination_reason is not LoopTerminationReason.OBJECTIVE_SATISFIED


@pytest.mark.asyncio
async def test_the_async_loop_uses_the_same_rules() -> None:
    agent = agent_for(ScriptedChatModel(queue=[PARTIAL, COMPLETE]))

    state = (await agent.ainvoke_loop(LoopInvocationRequest(input="Status?"))).state

    assert state.termination_reason is LoopTerminationReason.OBJECTIVE_SATISFIED


def test_at_least_one_fact_is_required() -> None:
    with pytest.raises(ValueError, match="at least one"):
        RequiredFactsEvaluator()
