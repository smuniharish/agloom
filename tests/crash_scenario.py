"""A Supervisor run that crashes its process mid-run, then resumes elsewhere.

Run by `test_recovery.py` as `python crash_scenario.py <crash|resume> <sync|async>
<directory>`. In `crash` mode the writer worker's model call kills the process
with `os._exit`, after the researcher worker already executed its tool. In
`resume` mode a fresh agent, sharing only the SQLite checkpoint file, resumes
the thread and prints the answer.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

from langchain_core.tools import tool
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agloom import (
    AgentConfig,
    CheckpointConfig,
    ResumeRequest,
    TopologyConfig,
    WorkerSpec,
    create_agent,
)
from helpers import Call, ScriptedChatModel, allow_threads, tool_call

CRASH_EXIT_CODE = 17
THREAD = {"configurable": {"thread_id": "crash-recovery"}}


def build(mode: str, ledger: Path, saver: Any) -> Any:
    @tool
    def record(note: str) -> str:
        """Record a research note."""
        with ledger.open("a", encoding="utf-8") as handle:
            handle.write(note + "\n")
        return "recorded"

    def respond(call: Call) -> Any:
        if call.wants("SupervisorRoute"):
            if "[writer]" in call.prompt:
                return tool_call(
                    "SupervisorRoute", {"next": "FINISH", "final_answer": "recovered"}
                )
            if "[researcher]" in call.prompt:
                return tool_call(
                    "SupervisorRoute", {"next": "writer", "assignment": "Write."}
                )
            return tool_call(
                "SupervisorRoute", {"next": "researcher", "assignment": "Research."}
            )
        if "You are researcher" in call.system:
            if call.last.type == "tool":
                return "research complete"
            return tool_call("record", {"note": "fact"})
        if mode == "crash":
            os._exit(CRASH_EXIT_CODE)
        return "prose"

    return create_agent(
        AgentConfig(
            model=ScriptedChatModel(responder=respond),
            tools=[record],
            topology=TopologyConfig(
                pattern="supervisor",
                workers=[
                    WorkerSpec(name="researcher", description="Finds facts."),
                    WorkerSpec(name="writer", description="Writes prose."),
                ],
            ),
            checkpoint=CheckpointConfig(checkpointer=saver, authorizer=allow_threads),
        )
    )


def run_sync(mode: str, directory: Path) -> None:
    with SqliteSaver.from_conn_string(str(directory / "checkpoints.sqlite")) as saver:
        agent = build(mode, directory / "ledger.txt", saver)
        if mode == "crash":
            agent.invoke("Answer it", THREAD)
        else:
            print(agent.resume(ResumeRequest(config=THREAD)).text)


async def run_async(mode: str, directory: Path) -> None:
    path = str(directory / "checkpoints.sqlite")
    async with AsyncSqliteSaver.from_conn_string(path) as saver:
        agent = build(mode, directory / "ledger.txt", saver)
        if mode == "crash":
            await agent.ainvoke("Answer it", THREAD)
        else:
            print((await agent.aresume(ResumeRequest(config=THREAD))).text)


if __name__ == "__main__":
    mode, flavor, directory = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    if flavor == "sync":
        run_sync(mode, directory)
    else:
        asyncio.run(run_async(mode, directory))
