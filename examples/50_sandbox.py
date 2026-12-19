"""Count rows inside an isolattice sandbox without giving the model a shell.

Requires a rootless Podman connection and the `docker.io/library/alpine:3.22`
image on that connection. Set `AGLOOM_PODMAN_CONNECTION` to the connection
name (`podman system connection list`). The demo exposes a fixed command
and passes the model's text as data, not as a program or arguments.

Run:
    uv run python examples/50_sandbox.py
"""

import asyncio
import json
import os

from _offline import DemoModel, ModelCall, call_tool
from isolattice import NetworkAccess, PodmanBackend, Sandbox, SandboxPolicy
from langchain_core.messages import ToolMessage

from agloom import (
    AgentConfig,
    SandboxToolConfig,
    TopologyConfig,
    create_agent,
    sandbox_tool,
)


async def main() -> None:
    connection = os.environ.get("AGLOOM_PODMAN_CONNECTION")
    if not connection:
        raise SystemExit("Set AGLOOM_PODMAN_CONNECTION to a rootless connection name.")
    runner = sandbox_tool(
        SandboxToolConfig(
            sandbox=Sandbox(
                backend=PodmanBackend(
                    connection=connection, image="docker.io/library/alpine:3.22"
                )
            ),
            policy=SandboxPolicy(
                network=NetworkAccess.NONE,
                read_only_root=True,
                execution_timeout=5,
            ),
            max_output_chars=256,
        )
    )

    async def count_rows(text: str) -> str:
        """Count the newline-terminated rows in a report."""
        if len(text) > 10_000:
            raise ValueError("report exceeds 10,000 characters")
        return await runner.ainvoke({"argv": ["/usr/bin/wc", "-l"], "stdin": text})

    def reply(call: ModelCall):
        latest = call.messages[-1]
        if isinstance(latest, ToolMessage):
            if not latest.text.startswith("{"):
                raise RuntimeError(latest.text)
            outcome = json.loads(latest.text)
            assert outcome["exit_code"] == 0, outcome
            assert not outcome["truncated"]
            return f"Rows: {outcome['stdout'].strip()}"
        assert call.tools == ("count_rows",)
        return call_tool("count_rows", text="2026-01\n2026-02\n2026-03\n")

    agent = create_agent(
        AgentConfig(
            model=DemoModel(reply=reply),
            tools=[count_rows],
            topology=TopologyConfig(pattern="react"),
        )
    )
    answer = await agent.ainvoke("Count the rows in the local monthly report.")
    assert answer.text == "Rows: 3"
    print(answer.text)


if __name__ == "__main__":
    asyncio.run(main())
