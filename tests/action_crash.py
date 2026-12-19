"""A process that dies at a chosen point around a consequential action.

Run by `test_policy.py` as `python action_crash.py <stage> <sync|async> <store>
<ledger> <lease-seconds>`. The process governs a `refund` with a
`PolicyManager` on the SQLite store and kills itself with `os._exit`:

* `before_claim`: after requesting approval for the refund, before any
  execution;
* `before_effect`: inside the operation, after the action was claimed and
  before the external effect;
* `after_effect`: inside the operation, after the external effect (a line in
  the ledger) and before its result is recorded.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from agentbarrier.errors import ApprovalRequired
from agentbarrier.runtime import (
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)

from agloom import PolicyExecutionRequest, PolicyManager

CRASH_EXIT_CODE = 19
ARGUMENTS = {"request_id": "R-1", "amount": 5}


def policy(store: SQLiteRuntimeStore, *, approvals: bool) -> PolicyManager:
    """Return the manager shared by the crashing process and the test."""
    effect = PolicyEffect.REQUIRE_APPROVAL if approvals else PolicyEffect.ALLOW
    return PolicyManager(
        policy=RuntimePolicy(
            version="crash-v1", rules=(PolicyRule("refunds", effect, tool="refund"),)
        ),
        store=store,
        consequential={"refund": "request_id"},
        namespace="crash",
        organization_id="acme",
        requested_by="agent",
    )


def main(stage: str, flavor: str, store_path: str, ledger: Path, lease: float) -> None:
    store = SQLiteRuntimeStore(store_path, execution_lease_seconds=lease)
    manager = policy(store, approvals=stage == "before_claim")

    def operation() -> str:
        if stage == "after_effect":
            with ledger.open("a", encoding="utf-8") as handle:
                handle.write("refund\n")
        os._exit(CRASH_EXIT_CODE)

    async def async_operation() -> str:
        return operation()

    try:
        if flavor == "async":
            asyncio.run(
                manager.aexecute(
                    PolicyExecutionRequest(
                        tool_name="refund",
                        arguments=ARGUMENTS,
                        operation=async_operation,
                    )
                )
            )
        else:
            manager.execute(
                PolicyExecutionRequest(
                    tool_name="refund", arguments=ARGUMENTS, operation=operation
                )
            )
    except ApprovalRequired:
        os._exit(CRASH_EXIT_CODE)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], Path(sys.argv[4]), float(sys.argv[5]))
