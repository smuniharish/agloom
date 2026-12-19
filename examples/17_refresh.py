"""Fresh sources: refresh-engine re-indexes changed data when the loop needs it.

Pass a `refresh_engine.RefreshEngine` as `refresh=` and allow refreshes with
`LoopPolicy(allow_refresh=True)`. When an iteration reports stale sources (here
a freshness probe compares the search index with the system of record), the
loop runs an incremental refresh (only changed documents are re-indexed) and
tries again with the fresh data. Agents with refresh use the async APIs.

Run:
    uv run python examples/17_refresh.py
"""

import asyncio
from typing import Any, Literal

from _support import real_model, verified_text
from refresh_engine import (
    DiscoveryResult,
    PlanAction,
    RefreshEngine,
    RefreshEngineConfig,
    RefreshOperationContext,
    RefreshRequest,
    Resource,
    ResourceSnapshot,
    ResourceSource,
)

from agloom import (
    AgentConfig,
    AgentEvent,
    DefaultLoopObserver,
    EventName,
    LoopAction,
    LoopConfig,
    LoopInvocationRequest,
    LoopObservation,
    LoopPolicy,
    LoopTerminationReason,
    ObservabilityConfig,
    TopologyConfig,
    TopologyName,
    create_agent,
)

POLICIES = {
    "returns": "Returns are accepted within 30 days of delivery.",
    "shipping": "Standard shipping takes 3 to 5 business days.",
}
INDEX: dict[str, str] = {}


class PolicySource(ResourceSource):
    """The system of record that refresh-engine watches."""

    async def discover(self) -> DiscoveryResult:
        return DiscoveryResult(resources=[Resource(name) for name in POLICIES])

    async def snapshot(self, resource: Resource) -> ResourceSnapshot:
        return ResourceSnapshot(
            resource.resource_id, content=POLICIES[resource.resource_id]
        )


async def reindex(context: RefreshOperationContext) -> None:
    """Apply one change to the search index."""
    resource_id, snapshot = context.resource.resource_id, context.snapshot
    if context.action is PlanAction.DELETE or snapshot is None:
        INDEX.pop(resource_id, None)
    else:
        INDEX[resource_id] = snapshot.content


def search_policies(topic: Literal["returns", "shipping"]) -> str:
    """Look up the current company policy for a topic."""
    return INDEX.get(topic, "No policy found for this topic.")


class FreshnessProbe(DefaultLoopObserver):
    """Reports stale sources when the index lags the system of record."""

    def observe(self, **kwargs: Any) -> LoopObservation:
        observation = super().observe(**kwargs)
        if not observation.success:
            return observation
        if INDEX != POLICIES:
            return observation.model_copy(
                update={
                    "refresh_required": True,
                    "feedback": ("The policy index lags the system of record.",),
                }
            )
        return observation.model_copy(update={"validation_passed": True})


async def main() -> None:
    events: list[AgentEvent] = []
    config = RefreshEngineConfig(source=PolicySource(), operation=reindex)
    async with RefreshEngine(config) as engine:
        initial = await engine.refresh(RefreshRequest())
        print(f"Initial index: {initial.refreshed_count} documents")
        POLICIES["returns"] = "Returns are accepted within 45 days of delivery."

        agent = create_agent(
            AgentConfig(
                model=real_model(),
                tools=[search_policies],
                topology=TopologyConfig(pattern="react"),
                loop=LoopConfig(
                    policy=LoopPolicy(max_iterations=3, allow_refresh=True),
                    observer=FreshnessProbe(),
                ),
                refresh=engine,
                observability=ObservabilityConfig(observers=[events.append]),
            )
        )
        result = await agent.ainvoke_loop(
            LoopInvocationRequest(
                input="Look up the returns policy: how many days do customers have to "
                "return a product?"
            )
        )

    state = result.state
    refreshed = [e.payload for e in events if e.name == EventName.LOOP_REFRESHED]
    assert [entry.decision.action for entry in state.history] == [
        LoopAction.REFRESH,
        LoopAction.COMPLETE,
    ], state.history
    assert refreshed, "the loop should refresh the stale index"
    assert refreshed[0]["refreshed"] == 1, refreshed
    assert state.termination_reason is LoopTerminationReason.VALIDATED
    assert state.active_topology is TopologyName.REACT
    print(verified_text(result.result, "45"))
    print(f"Refreshed {refreshed[0]['refreshed']} changed document mid-run.")


if __name__ == "__main__":
    asyncio.run(main())
