"""Checkpoints: recover conversation history from a reopened SQLite database.

With a LangGraph checkpointer, Agloom keeps each thread's conversation, so
every turn passes only the new user message. A `CheckpointConfig.authorizer` must
approve the caller's `thread_id`. This example uses a prefix check; a deployed
application must verify thread ownership against the caller's identity.
This example uses a scripted model and reopens the SQLite checkpoint in the
same process. See example 47 for recovery across processes with PostgreSQL.

Run:
    uv run python examples/21_checkpoint_resume.py
"""

import tempfile
from pathlib import Path
from uuid import uuid4

from _offline import DemoModel, ModelCall
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver

from agloom import (
    Agent,
    AgentConfig,
    CheckpointConfig,
    ConfigurationError,
    TopologyConfig,
    create_agent,
)


def authorize(thread_id: str) -> bool:
    """Admit only customer threads; a real app checks the caller's tenant."""
    return thread_id.startswith("customer-")


def support_agent(saver: SqliteSaver) -> Agent:
    def reply(call: ModelCall) -> str:
        recalled = next(
            (
                message.text.removeprefix("Remember this order and color: ")
                for message in call.messages[:-1]
                if message.type == "human"
                and message.text.startswith("Remember this order and color: ")
            ),
            None,
        )
        latest = call.messages[-1].text
        if latest.startswith("Remember this order and color: "):
            return "Noted."
        assert latest == "What order and color did I mention?"
        return recalled or "No order recorded in this thread."

    return create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            topology=TopologyConfig(pattern="react"),
            checkpoint=CheckpointConfig(checkpointer=saver, authorizer=authorize),
        )
    )


def main() -> None:
    order = f"ORD-{uuid4().hex[:8]}, blue"
    config: RunnableConfig = {"configurable": {"thread_id": "customer-1842"}}
    with tempfile.TemporaryDirectory() as folder:
        database = str(Path(folder) / "checkpoints.sqlite")

        with SqliteSaver.from_conn_string(database) as saver:
            agent = support_agent(saver)
            try:
                confirmation = agent.invoke(
                    f"Remember this order and color: {order}", config
                )
                assert confirmation.text == "Noted."
                checkpoint_id = agent.get_state(config).config["configurable"][
                    "checkpoint_id"
                ]
            finally:
                agent.close()

        with SqliteSaver.from_conn_string(database) as saver:
            agent = support_agent(saver)
            try:
                restored = agent.get_state(config)
                assert restored.config["configurable"]["checkpoint_id"] == checkpoint_id
                question = "What order and color did I mention?"
                answer = agent.invoke(question, config)
                assert answer.text == order
                unrelated = {"configurable": {"thread_id": "customer-2094"}}
                unrelated_answer = agent.invoke(question, unrelated)
                assert unrelated_answer.text == "No order recorded in this thread."
                print(f"Reopened checkpoint and recovered: {order}")

                try:
                    agent.invoke(question, {"configurable": {"thread_id": "x"}})
                except ConfigurationError as refused:
                    print(f"Unauthorized thread refused: {refused}")
                else:
                    raise AssertionError("unauthorized threads must be refused")
            finally:
                agent.close()


if __name__ == "__main__":
    main()
