# Quickstart

This page builds your first agent: install Agloom, point it at an
OpenAI-compatible model, create an agent with one tool, invoke it, see how
Agloom chose to run each request, and pin a topology.

## 1. Install

=== "pip"

    ```bash
    pip install agloom langchain-openai
    ```

=== "uv"

    ```bash
    uv add agloom langchain-openai
    ```

The commands above install the published package. To follow this guide with
the unreleased 3.0.0 code, use the [development checkout](installation.md#install-the-package)
instead. See [Installation](installation.md) for supported Python versions
and extras.

## 2. Configure the model

`ChatOpenAI` reads its endpoint from standard environment variables. Set them
in your shell or secret manager; never put keys in code.

=== "bash"

    ```bash
    export OPENAI_API_KEY="<your-api-key>"
    export OPENAI_BASE_URL="<an OpenAI-compatible base URL>"  # omit for OpenAI
    export OPENAI_MODEL="<model-name>"
    ```

=== "PowerShell"

    ```powershell
    $env:OPENAI_API_KEY = "<your-api-key>"
    $env:OPENAI_BASE_URL = "<an OpenAI-compatible base URL>"  # omit for OpenAI
    $env:OPENAI_MODEL = "<model-name>"
    ```

```python
import os

from langchain_openai import ChatOpenAI

model = ChatOpenAI(model=os.environ["OPENAI_MODEL"])
```

Any LangChain chat model works. Tools need tool calling; automatic execution
selection needs structured output.

## 3. Create and invoke an agent

[`create_agent`](../api/agent.md#agloom.create_agent) takes one
[`AgentConfig`](../api/agent.md#agloom.AgentConfig); only `model` is required.

```python
from langchain_core.tools import tool

from agloom import AgentConfig, create_agent


@tool
def order_status(order_id: str) -> str:
    """Return the shipping status of an order, for example A-1001."""
    statuses = {
        "A-1001": "delivered on 2 October",
        "A-1002": "in transit, arriving 8 October",
    }
    return statuses.get(order_id.strip().upper(), "unknown order")


agent = create_agent(AgentConfig(model=model, tools=[order_status]))

print(agent.invoke("Write a one-line welcome for a new customer.").text)
print(agent.invoke("Where is order A-1002?").text)
```

Output from a live run (wording varies by model):

```text
Welcome aboard — we're delighted to have you with us!
Order A-1002 is in transit and is arriving on 8 October.
```

For each request, Agloom first analyzes the task against the available tools.
The greeting needs no tools, so it runs **DIRECT**: one plain model call. The
order question needs `order_status`, so it runs the **ReAct** topology, which
calls the tool and answers.

`invoke` accepts text, LangChain messages, or a mapping with `messages`, and
returns an `AIMessage` (or a mapping with `messages` for mapping input). Every
method has an async twin, such as `ainvoke`.

## 4. See what Agloom decided

Every decision is an [`AgentEvent`](../api/observability.md#agloom.AgentEvent).
Pass any callable, or a built-in observer such as
[`LoggingObserver`](../api/observability.md#agloom.LoggingObserver), through
`ObservabilityConfig(observers=[...])`:

```python
from agloom import AgentEvent, EventName, ObservabilityConfig


def show_selection(event: AgentEvent) -> None:
    if event.name == EventName.TOPOLOGY_SELECTED:
        print(event.payload["mode"], event.topology, event.payload["reason"])


traced = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        observability=ObservabilityConfig(observers=[show_selection]),
    )
)
traced.invoke("Where is order A-1001?")
```

```text
topology react selected from the task requirements
```

`event.topology` is `None` for DIRECT. See the [event catalog](../concepts/observability.md#event-catalog).

## 5. Pin a topology

Automatic selection costs one structured analysis call per request. When you
already know the right structure, pin a topology to skip analysis, or pass a
list to restrict the choice:

```python
from agloom import TopologyConfig

pinned = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        topology=TopologyConfig(pattern="react"),
    )
)
constrained = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        topology=TopologyConfig(pattern=["react", "reflection"]),
    )
)
```

An allow-list always selects one of its topologies, never DIRECT. See
[Execution selection](../concepts/execution-selection.md) and
[Topologies](../concepts/topologies.md).

## Next steps

- Every configuration section and default:
  [Configuration basics](configuration.md).
- Govern tool calls and require approvals:
  [Policies and approvals](../concepts/policies.md) and
  [Writing policies](../guides/writing-policies.md).
- Iterate until an objective is met: [Loop Engineering](../concepts/loop-engineering.md)
  and the [Loops guide](../guides/loops.md).
- Stream tokens and progress: [Streaming](../guides/streaming.md).
- Persist, pause, and resume runs:
  [Human-in-the-loop and resume](../guides/human-in-the-loop.md).
- Runnable scripts and reference apps: [Examples](../examples/index.md).
