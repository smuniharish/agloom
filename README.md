# Agloom

Agloom is a Python library for orchestrating LangChain agents. Simple requests
can use one model call after analysis; more complex work can use a multi-step
LangGraph workflow. You set which tools can run, which calls need approval,
and when the agent should stop.

[Documentation](https://agloom.readthedocs.io/en/latest/) |
[Examples](https://github.com/smuniharish/agloom/tree/master/examples) |
[API reference](https://agloom.readthedocs.io/en/latest/api/)

## What you can do

- After an analysis call, answer a simple request with one model call or
  choose a planner, supervisor, pipeline, or another
  [execution pattern](https://agloom.readthedocs.io/en/latest/concepts/topologies/).
  Pin a pattern to skip analysis when you know how the request should run.
- [Allow, deny, or require approval](https://agloom.readthedocs.io/en/latest/concepts/policies/)
  for governed tool calls. Record consequential actions and reconcile unknown
  outcomes without repeating the action.
- [Evaluate progress](https://agloom.readthedocs.io/en/latest/concepts/loop-engineering/),
  pause for a person, and continue a checkpointed run. Restart recovery
  requires a durable checkpointer.
- Connect MCP capabilities, serve and call A2A agents, and observe runs with
  structured events or OpenTelemetry.

## Install

Use Python 3.12, 3.13, or 3.14. The published package is available from PyPI:

```bash
pip install agloom
```

The Quickstart and examples below require the unreleased **3.0.0** code from
this repository. To try them, clone the repository and run this command from
the checkout:

```bash
uv sync --locked --all-extras --all-groups
```

## Quickstart

To try Agloom without model credentials, skip to the
[calculation example](#practical-example-review-a-calculated-result).

Set `OPENAI_API_KEY` and `OPENAI_MODEL`. Save the snippet as `quickstart.py`
in the checkout and run `uv run python quickstart.py`. The development
environment includes `langchain-openai`; install that package separately
in a standalone application.

```python
import os

from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from agloom import AgentConfig, TopologyConfig, create_agent


@tool
def order_status(order_id: str) -> str:
    """Look up the shipping status by order ID."""
    return {"A-1002": "In transit"}.get(order_id, "Unknown order")


agent = create_agent(
    AgentConfig(
        model=ChatOpenAI(model=os.environ["OPENAI_MODEL"]),
        tools=[order_status],
        topology=TopologyConfig(pattern="react"),
    )
)
print(agent.invoke("Use the order status tool for A-1002.").text)
```

## Practical example: review a calculated result

```bash
uv run python examples/10_hybrid.py
```

No credentials are needed. ReAct totals two traffic figures with a calculator
tool, then Reflection checks the resulting draft. The example asserts that
the tool ran and its output reached the review.

For longer workflows, start with the [guides](https://agloom.readthedocs.io/en/latest/guides/)
or [reference applications](https://agloom.readthedocs.io/en/latest/examples/#reference-applications).
See [security](https://github.com/smuniharish/agloom/blob/master/SECURITY.md)
for reporting guidance and [LICENSE](https://github.com/smuniharish/agloom/blob/master/LICENSE)
for Apache-2.0 terms.
