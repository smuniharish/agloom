"""Checkpoint resume: a new agent continues a stopped loop in the same process.

After `agent.stop()`, a new agent opens the same SQLite database and calls
`agent.resume(ResumeRequest(config=config))`. The trace shows that the iteration
is not repeated. The model is scripted and the simulated ledger lives in
memory, so this example does not demonstrate process-restart recovery or
durability of tool effects.

Run:
    uv run python examples/34_loop_checkpoint_resume.py
"""

import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from _offline import DemoModel, ModelCall, call_tool
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver

from agloom import (
    Agent,
    AgentConfig,
    AgentEvent,
    CancellationError,
    CheckpointConfig,
    DefaultLoopEvaluator,
    DefaultLoopObserver,
    EventName,
    LoopConfig,
    LoopObservation,
    LoopPolicy,
    ObservabilityConfig,
    Observer,
    ResumeRequest,
    TopologyConfig,
    create_agent,
)

REGIONS = ("EU", "US", "APAC")


class Operator(Observer):
    """Stops the agent when a given iteration starts."""

    def __init__(self, iteration: int) -> None:
        self.iteration = iteration
        self.agent: Agent | None = None

    def on_event(self, event: AgentEvent) -> None:
        started = event.name == EventName.LOOP_ITERATION_STARTED
        if started and event.payload["iteration"] == self.iteration and self.agent:
            self.agent.stop()


def main() -> None:
    closed: list[str] = []
    window_open = False
    config: RunnableConfig = {"configurable": {"thread_id": "close-2026-09"}}

    def close_next_region() -> str:
        """Close one region's month-end books in the current ledger session."""
        nonlocal window_open
        assert window_open
        window_open = False
        region = REGIONS[len(closed)]
        closed.append(region)
        return f"Books closed for {region} ({len(closed)}/{len(REGIONS)})."

    def ledger_session(event: AgentEvent) -> None:
        nonlocal window_open
        if event.name == EventName.LOOP_ITERATION_STARTED:
            window_open = True

    def reply(call: ModelCall) -> AIMessage | str:
        latest = call.messages[-1]
        if isinstance(latest, ToolMessage):
            return latest.text
        return call_tool("close_next_region")

    class CloseProgress(DefaultLoopObserver):
        def observe(self, **kwargs: Any) -> LoopObservation:
            observation = super().observe(**kwargs)
            if not observation.success:
                return observation
            return observation.model_copy(
                update={"objective_progress": len(closed) / len(REGIONS)}
            )

    def month_end_agent(
        saver: SqliteSaver, observer: Observer | Callable[[AgentEvent], None]
    ) -> Agent:
        return create_agent(
            AgentConfig(
                model=DemoModel(reply=reply),
                tools=[close_next_region],
                topology=TopologyConfig(pattern="react"),
                checkpoint=CheckpointConfig(
                    checkpointer=saver,
                    authorizer=lambda thread_id: thread_id == "close-2026-09",
                ),
                loop=LoopConfig(
                    policy=LoopPolicy(max_iterations=5),
                    observer=CloseProgress(),
                    evaluator=DefaultLoopEvaluator(),
                ),
                observability=ObservabilityConfig(observers=[ledger_session, observer]),
            )
        )

    with tempfile.TemporaryDirectory() as folder:
        database = str(Path(folder) / "loops.sqlite")

        with SqliteSaver.from_conn_string(database) as saver:
            operator = Operator(iteration=2)
            agent = month_end_agent(saver, operator)
            operator.agent = agent
            try:
                agent.invoke("Close the month-end books of every region.", config)
            except CancellationError:
                assert closed == ["EU"], closed
                print(f"Stopped during iteration 2; closed so far: {closed}")
            else:
                raise AssertionError("the operator should stop the run")
            finally:
                agent.close()

        started: list[int] = []

        def record_start(event: AgentEvent) -> None:
            if event.name == EventName.LOOP_ITERATION_STARTED:
                started.append(event.payload["iteration"])

        with SqliteSaver.from_conn_string(database) as saver:
            restarted = month_end_agent(saver, record_start)
            try:
                answer = restarted.resume(ResumeRequest(config=config))
            finally:
                restarted.close()

    assert closed == list(REGIONS), closed
    assert started == [2, 3], started
    print(f"Resumed at iteration {started[0]}; every region closed exactly once.")
    assert answer.text == "Books closed for APAC (3/3)."
    print(answer.text)


if __name__ == "__main__":
    main()
