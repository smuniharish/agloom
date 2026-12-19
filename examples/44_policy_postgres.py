"""PostgreSQL policy state: approvals, receipts, and uncertain outcomes.

`PostgresRuntimeStore` persists policy actions, decisions, execution claims,
and receipts. The agent uses `InMemorySaver` for graph checkpoints; those do
not survive restart. A scripted model and a simulated bank keep the example
local. Use a disposable PostgreSQL database: this run creates and deletes its
own schema.

* A wire over $10,000 waits for approval (`APPROVAL_INTERRUPT`). A reviewer
  approves it through their own connection, and the resumed run sends the
  wire once.
* When a consequential tool fails, its outcome is unknown: did the bank book
  the wire before the connection failed? The run pauses with a
  `RECONCILIATION_INTERRUPT` until an operator checks with the bank and
  reconciles the action through their own connection. The resumed agent
  then retries the call. A committed action replays the operator's evidence
  to the model; one that was not committed runs once more. Because the
  operator reconciles from the bank's records, the bank books the wire once
  either way. Without a checkpointer, and from
  `PolicyManager.execute`, the failure raises agentbarrier's
  `ActionOutcomeUnknown` with the action instead.

Run (with a PostgreSQL URL in `AGLOOM_POSTGRES_URL`):
    uv run python examples/44_policy_postgres.py
"""

import os
import re
import uuid

import psycopg
from _offline import DemoModel, ModelCall, call_tool
from _support import verified_text
from agentbarrier import Decision
from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    PostgresRuntimeStore,
    RuntimePolicy,
    RuntimeReconciliation,
    RuntimeStatus,
)
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from psycopg import sql

from agloom import (
    APPROVAL_INTERRUPT,
    RECONCILIATION_INTERRUPT,
    Agent,
    AgentConfig,
    CheckpointConfig,
    ExecutionPaused,
    PolicyManager,
    ResumeRequest,
    TopologyConfig,
    create_agent,
)

STATEMENT = "BS-4471"
TREASURY_POLICY = RuntimePolicy(
    version="treasury-2026-10",
    rules=(
        PolicyRule(
            "review wires over $10,000",
            PolicyEffect.REQUIRE_APPROVAL,
            tool="send_wire",
            conditions=(ArgumentCondition("amount", ConditionOperator.GT, 10_000),),
        ),
        PolicyRule("allow wires", PolicyEffect.ALLOW, tool="send_wire"),
    ),
)
wires: list[str] = []
"""Wires the bank booked."""
faults: dict[str, str] = {}
"""One-off bank connection faults by transfer id."""


def send_wire(transfer_id: str, beneficiary: str, amount: float) -> str:
    """Simulate a bank wire; the policy store tracks each transfer ID."""
    fault = faults.pop(transfer_id, None)
    if fault == "lost request":
        raise ConnectionError("the request did not reach the bank")
    wires.append(transfer_id)
    if fault == "lost confirmation":
        raise TimeoutError("the bank did not confirm the wire in time")
    return f"Wire {transfer_id} of ${amount:,.2f} sent to {beneficiary}."


def new_transfer() -> tuple[str, RunnableConfig]:
    transfer_id = f"TX-{uuid.uuid4().hex[:8].upper()}"
    return transfer_id, {"configurable": {"thread_id": f"treasury-{transfer_id}"}}


def approve_a_large_wire(
    agent: Agent, store: PostgresRuntimeStore, url: str, schema: str
) -> None:
    transfer_id, config = new_transfer()
    try:
        agent.invoke(
            f"Wire $12,500 to Globex Ltd with transfer id {transfer_id}.", config
        )
    except ExecutionPaused as paused:
        approval = paused.interrupts[0].value
    else:
        raise AssertionError("wires over $10,000 must wait for approval")
    assert approval["type"] == APPROVAL_INTERRUPT, approval
    print(f"Awaiting approval: {approval['tool']} {approval['arguments']}")

    action_id = approval["action_id"]
    with PostgresRuntimeStore(url, schema=schema) as reviewer:
        reviewer.decide(action_id, Decision.APPROVE, decided_by="treasury")
    with PostgresRuntimeStore(url, schema=schema) as reader:
        approved = reader.get_action(action_id)
        assert approved.status == RuntimeStatus.APPROVED
        assert approved.decided_by == "treasury"

    answer = agent.resume(ResumeRequest(config=config))
    print(verified_text(answer, transfer_id))
    assert wires.count(transfer_id) == 1, wires
    receipts = store.receipts(action_id=action_id)
    assert receipts
    print(f"Executed once with {len(receipts)} audit receipts.")


def reconcile_an_unknown_outcome(
    agent: Agent, url: str, schema: str, *, booked: bool
) -> None:
    transfer_id, config = new_transfer()
    faults[transfer_id] = "lost confirmation" if booked else "lost request"
    try:
        agent.invoke(
            f"Wire $2,500 to Initech with transfer id {transfer_id} and quote "
            "the bank's confirmation.",
            config,
        )
    except ExecutionPaused as paused:
        unknown = paused.interrupts[0].value
    else:
        raise AssertionError("a failed wire must wait for reconciliation")
    assert unknown["type"] == RECONCILIATION_INTERRUPT, unknown
    print(f"Outcome unknown after {unknown['error']}: {unknown['arguments']}")

    # The operator checks with the bank, then records what it found.
    with PostgresRuntimeStore(url, schema=schema) as operator:
        if booked:
            operator.reconcile(
                unknown["action_id"],
                RuntimeReconciliation.COMMITTED,
                resolved_by="treasury-ops",
                reason=f"Bank statement {STATEMENT} lists the wire.",
                result=f"Wire {transfer_id} confirmed on bank statement {STATEMENT}.",
            )
        else:
            operator.reconcile(
                unknown["action_id"],
                RuntimeReconciliation.NOT_COMMITTED,
                resolved_by="treasury-ops",
                reason="The bank has no record of the wire.",
            )

    answer = agent.resume(ResumeRequest(config=config))
    print(verified_text(answer, STATEMENT if booked else transfer_id))
    assert wires.count(transfer_id) == 1, wires


def reply(call: ModelCall):
    latest = call.messages[-1]
    if latest.type == "tool":
        return latest.text
    request = re.search(
        r"Wire \$([\d,]+) to (.+?) with transfer id (TX-[A-Z0-9]{8})", latest.text
    )
    assert request, latest.text
    amount, beneficiary, transfer_id = request.groups()
    return call_tool(
        "send_wire",
        transfer_id=transfer_id,
        beneficiary=beneficiary,
        amount=float(amount.replace(",", "")),
    )


def demonstrate_policy(url: str, schema: str, store: PostgresRuntimeStore) -> None:
    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            tools=[send_wire],
            topology=TopologyConfig(pattern="react"),
            policy=PolicyManager(
                policy=TREASURY_POLICY,
                store=store,
                consequential={"send_wire": "transfer_id"},
                namespace="treasury",
                organization_id="acme",
            ),
            checkpoint=CheckpointConfig(
                checkpointer=InMemorySaver(),
                authorizer=lambda thread_id: thread_id.startswith("treasury-"),
            ),
        )
    )

    approve_a_large_wire(agent, store, url, schema)
    reconcile_an_unknown_outcome(agent, url, schema, booked=True)
    reconcile_an_unknown_outcome(agent, url, schema, booked=False)
    assert store.verify_receipt_chain()
    print("Receipt chain verified.")


def main() -> None:
    url = os.environ.get("AGLOOM_POSTGRES_URL")
    if not url:
        raise SystemExit("Set AGLOOM_POSTGRES_URL to a disposable PostgreSQL database.")
    schema = f"agloom_demo_{uuid.uuid4().hex}"
    try:
        with PostgresRuntimeStore(
            url, schema=schema, create_schema=True, migrate=True
        ) as store:
            demonstrate_policy(url, schema, store)
    finally:
        with psycopg.connect(url) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(schema)
                )
            )


if __name__ == "__main__":
    main()
