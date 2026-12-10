"""In-process loops: stream progress and stop cooperatively.

Long objectives run as many bounded iterations. Watch them live with
`astream(stream_mode="custom")`, which yields Agloom's loop events as they
happen. The scripted migration accepts two tables per maintenance window.
Checkpoints and progress are in memory: restarting the process loses both.
After verifying a complete migration, start a second run and request
cooperative cancellation while its first tool is waiting.

Run:
    uv run python examples/39_loop_long_running.py
"""

import asyncio
from typing import Any

from _offline import DemoModel, ModelCall, call_tool
from langgraph.checkpoint.memory import InMemorySaver

from agloom import (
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
    TopologyConfig,
    create_agent,
)

TABLES = ("customers", "orders", "invoices", "payments", "shipments")


async def run_migration(*, cancel: bool) -> None:
    migrated: list[str] = []
    remaining = 0
    entered, released, cleaned_up = asyncio.Event(), asyncio.Event(), asyncio.Event()

    def maintenance_window(event: AgentEvent) -> None:
        nonlocal remaining
        if event.name == EventName.LOOP_ITERATION_STARTED:
            remaining = 2

    async def migrate_next_table() -> str:
        """Simulate migrating the next pending table."""
        nonlocal remaining
        if cancel:
            entered.set()
            try:
                await released.wait()
                return "Maintenance window closed before work began."
            finally:
                cleaned_up.set()
        if not remaining:
            return "Maintenance window exhausted."
        remaining -= 1
        migrated.append(TABLES[len(migrated)])
        return f"Migrated {migrated[-1]} ({len(migrated)}/{len(TABLES)})."

    def reply(call: ModelCall):
        if call.messages[-1].type == "tool" and (
            not remaining or len(migrated) == len(TABLES) or cancel
        ):
            return f"Migrated {len(migrated)} tables so far."
        return call_tool("migrate_next_table")

    class MigrationProgress(DefaultLoopObserver):
        def observe(self, **kwargs: Any) -> LoopObservation:
            observation = super().observe(**kwargs)
            if not observation.success:
                return observation
            return observation.model_copy(
                update={"objective_progress": len(migrated) / len(TABLES)}
            )

    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            tools=[migrate_next_table],
            topology=TopologyConfig(pattern="react"),
            checkpoint=CheckpointConfig(
                checkpointer=InMemorySaver(),
                authorizer=lambda thread_id: thread_id.startswith("migration-"),
            ),
            loop=LoopConfig(
                policy=LoopPolicy(max_iterations=10, max_duration=900, history_limit=5),
                observer=MigrationProgress(),
                evaluator=DefaultLoopEvaluator(),
            ),
            observability=ObservabilityConfig(observers=[maintenance_window]),
        )
    )
    config = {"configurable": {"thread_id": "migration-demo"}}

    async def stop_during_tool() -> None:
        await entered.wait()
        agent.stop()
        released.set()

    summary: dict[str, Any] | None = None
    async with asyncio.timeout(30), asyncio.TaskGroup() as tasks:
        if cancel:
            tasks.create_task(stop_during_tool())
        try:
            async for event in agent.astream(
                "Migrate every table and report progress.", config, stream_mode="custom"
            ):
                if event["agloom_event"] == EventName.LOOP_ITERATION_COMPLETED:
                    print(
                        f"Iteration {event['iteration']}: "
                        f"{event['progress_status']} ({event['action']})"
                    )
                elif event["agloom_event"] == EventName.LOOP_COMPLETED:
                    summary = event
        except CancellationError:
            if not cancel:
                raise
            assert cleaned_up.is_set()
            assert not migrated
            assert summary is None
            print("Cancelled after the in-flight tool released its resources.")
            return
    assert not cancel, "the second run should have cancelled"
    assert migrated == list(TABLES), migrated
    assert summary is not None
    assert summary["termination_reason"] == "objective_satisfied"
    assert summary["iterations"] == 3


async def main() -> None:
    await run_migration(cancel=False)
    await run_migration(cancel=True)


if __name__ == "__main__":
    asyncio.run(main())
