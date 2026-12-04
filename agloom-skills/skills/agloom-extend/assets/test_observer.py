"""Tests for the observer template; keep them when you adapt it."""

from __future__ import annotations

from observer_template import AuditTrailObserver
from scripted_model import ScriptedChatModel

from agloom import (
    AgentConfig,
    EventName,
    ObservabilityConfig,
    TopologyConfig,
    create_agent,
)


def run(observer: AuditTrailObserver) -> str:
    agent = create_agent(
        AgentConfig(
            model=ScriptedChatModel(queue=["Order A-1 shipped."]),
            topology=TopologyConfig(pattern="react"),
            observability=ObservabilityConfig(observers=[observer]),
        )
    )
    return agent.invoke("Where is order A-1? My card is 4111 1111 1111 1111.").text


def test_a_run_is_recorded_from_start_to_completion() -> None:
    observer = AuditTrailObserver()

    assert run(observer) == "Order A-1 shipped."

    names = [record["event"] for record in observer.records]
    assert names.index(EventName.EXECUTION_STARTED) < names.index(
        EventName.EXECUTION_COMPLETED
    )


def test_every_record_of_a_run_shares_its_run_id() -> None:
    observer = AuditTrailObserver()
    run(observer)

    run_ids = {
        record["run_id"]
        for record in observer.records
        if record["event"] != EventName.AGENT_CREATED
    }
    assert len(run_ids) == 1


def test_the_selected_topology_is_recorded() -> None:
    observer = AuditTrailObserver()
    run(observer)

    selected = [
        r for r in observer.records if r["event"] == EventName.TOPOLOGY_SELECTED
    ]
    assert [record["topology"] for record in selected] == ["react"]


def test_records_never_contain_the_prompt() -> None:
    observer = AuditTrailObserver()
    run(observer)

    assert "4111" not in repr(observer.records)


def test_nothing_is_forwarded_after_shutdown() -> None:
    forwarded: list[dict[str, object]] = []
    observer = AuditTrailObserver(forwarded.append)
    observer.shutdown()
    observer.shutdown()

    run(observer)

    assert forwarded == []
