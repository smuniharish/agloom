"""Explainability: opt-in capture of what the agent did, for audit and explanation.

Pass a `agxai.XAIRuntime` as `explainability=` to instrument the
agent's model and graph runs: node executions, tool executions, and state
transitions are recorded per run. It is opt-in, so agents without it pay
nothing. Register an observability provider (for example
`LangfuseObservability`) on the runtime to export the records.
This example uses a scripted model and inspects the locally collected run.

Run:
    uv run python examples/18_explainability.py
"""

from contextlib import ExitStack

from _offline import DemoModel, ModelCall, call_tool
from agxai import XAIConfig, XAIRuntime
from langchain_core.messages import AIMessage

from agloom import AgentConfig, ObservabilityConfig, TopologyConfig, create_agent


def order_status(order_id: str) -> str:
    """Return the shipping status of an order."""
    return f"Order {order_id} left the Rotterdam warehouse and arrives Friday."


def reply(call: ModelCall) -> str | AIMessage:
    if call.messages[-1].type == "tool":
        return call.messages[-1].text
    return call_tool("order_status", order_id="A-1001")


def main() -> None:
    with ExitStack() as cleanup:
        xai = XAIRuntime(
            XAIConfig(application_id="agloom-examples", graph_id="support-agent")
        )
        cleanup.callback(lambda: xai.run_sync(xai.close()))
        agent = create_agent(
            AgentConfig(
                model=DemoModel(reply=reply),
                tools=[order_status],
                topology=TopologyConfig(pattern="react"),
                observability=ObservabilityConfig(explainability=xai),
            )
        )
        cleanup.callback(agent.close)
        with xai.collect_runs() as runs:
            answer = agent.invoke("Where is order A-1001 and when will it arrive?")

    assert "A-1001" in answer.text, answer.text
    assert "Friday" in answer.text, answer.text
    print(answer.text)
    tools = [tool.tool_name for run in runs for tool in run.execution.tools]
    nodes = [node.node_id for run in runs for node in run.execution.nodes]
    assert "order_status" in tools, tools
    assert {"model", "tools"} <= set(nodes), nodes
    print(f"Captured {len(runs)} run(s): nodes {nodes}, tools {tools}")


if __name__ == "__main__":
    main()
