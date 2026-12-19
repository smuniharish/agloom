"""PostgreSQL checkpointer: resume a thread across a process boundary.

The first worker exits at a breakpoint before a read-only tool call. The
second verifies the saved checkpoint, resumes the tool call, and answers
a follow-up from thread history. Only the thread and checkpoint IDs are
passed to the second worker. Models are scripted, and the demo thread is
deleted afterwards. Use a disposable database: `setup()` creates tables.

Run (with a PostgreSQL URL in `AGLOOM_POSTGRES_URL`):
    uv run python examples/47_postgres_checkpointer.py
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from _offline import DemoModel, ModelCall, call_tool
from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver

from agloom import (
    Agent,
    AgentConfig,
    CheckpointConfig,
    ExecutionPaused,
    ResumeRequest,
    TopologyConfig,
    create_agent,
)


def routing_note(ticket_id: str, team: str) -> str:
    """Return a routing note without changing a real ticket."""
    return f"Route {ticket_id} to {team}."


def support_agent(saver: PostgresSaver, thread: str, *, resuming: bool) -> Agent:
    def reply(call: ModelCall):
        latest = call.messages[-1]
        if isinstance(latest, ToolMessage):
            return latest.text
        if latest.text == "What was the last routing note?":
            return next(
                message.text
                for message in reversed(call.messages[:-1])
                if message.type == "ai" and message.text.startswith("Route ")
            )
        assert not resuming, "the new worker must reuse the persisted tool call"
        _, ticket_id, team = latest.text.split()
        return call_tool("routing_note", ticket_id=ticket_id, team=team)

    return create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            tools=[routing_note],
            topology=TopologyConfig(pattern="react"),
            checkpoint=CheckpointConfig(
                interrupt_before=["tools"],
                checkpointer=saver,
                authorizer=lambda thread_id: thread_id == thread,
            ),
        )
    )


def run_worker(url: str, stage: str, thread: str, checkpoint: str | None) -> None:
    config: RunnableConfig = {"configurable": {"thread_id": thread}}
    with PostgresSaver.from_conn_string(url) as saver:
        agent = support_agent(saver, thread, resuming=stage == "resume")
        if stage == "pause":
            ticket_id = f"T-{uuid4().hex[:8]}"
            try:
                agent.invoke(f"Route {ticket_id} payments", config)
            except ExecutionPaused as paused:
                paused_thread = paused.thread_id
            else:
                raise AssertionError("the run should pause before the tool call")
            assert paused_thread == thread
            print(f"First worker {os.getpid()} paused; exiting.")
            return

        snapshot = agent.get_state(config)
        assert snapshot.config["configurable"]["thread_id"] == thread
        assert snapshot.config["configurable"]["checkpoint_id"] == checkpoint
        assert snapshot.next
        recovered = agent.resume(ResumeRequest(config=config)).text
        assert re.fullmatch(r"Route T-[a-f0-9]{8} to payments\.", recovered)
        assert agent.invoke("What was the last routing note?", config).text == recovered
        print(
            f"Second worker {os.getpid()} recovered checkpoint {checkpoint}: "
            f"{recovered}"
        )


def launch_worker(stage: str, thread: str, *args: str) -> None:
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), stage, thread, *args],
        check=True,
        timeout=60,
    )


def main() -> None:
    url = os.environ.get("AGLOOM_POSTGRES_URL")
    if not url:
        raise SystemExit(
            "Set AGLOOM_POSTGRES_URL to a PostgreSQL URL, for example "
            "postgresql://agloom@localhost:5432/agloom"
        )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", nargs="?", choices=("pause", "resume"))
    parser.add_argument("thread", nargs="?")
    parser.add_argument("checkpoint", nargs="?")
    args = parser.parse_args()
    if args.stage:
        if not args.thread or (args.stage == "resume" and not args.checkpoint):
            parser.error("worker needs a thread ID and, on resume, a checkpoint ID")
        run_worker(url, args.stage, args.thread, args.checkpoint)
        return

    thread = f"ticket-{uuid4().hex}"
    config: RunnableConfig = {"configurable": {"thread_id": thread}}
    with PostgresSaver.from_conn_string(url) as saver:
        saver.setup()
        try:
            launch_worker("pause", thread)
            paused = saver.get_tuple(config)
            assert paused is not None
            launch_worker("resume", thread, paused.checkpoint["id"])
        finally:
            saver.delete_thread(thread)
        assert saver.get_tuple(config) is None


if __name__ == "__main__":
    main()
