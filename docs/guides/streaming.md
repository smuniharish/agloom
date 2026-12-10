# Stream output

This guide shows how to stream a run to your users: model tokens as they are
generated, Agloom events as decisions happen, or both, synchronously or
asynchronously.

**Goal:** a client that shows progress while the agent works.

## Prerequisites

- An agent created with `create_agent(AgentConfig(...))`.
- A chat model that supports streaming, for token output.

## Choose a stream mode

`agent.stream` and `agent.astream` accept LangGraph stream modes and cover the
whole run, including the topology that executes the request.

| You want | Use | Each item |
| --- | --- | --- |
| Model tokens as they are generated | `stream_mode="messages"` | `(token, metadata)` |
| Agloom events (selection, routing, policy, loop) | `stream_mode="custom"` | an event dictionary |
| Both | `stream_mode=["messages", "custom"]` | `(mode, chunk)` |
| Loop progress | `stream_mode="updates"` (the default) | a step update |

`messages` and `custom` include every agent of multi-agent topologies; other
modes report the top level unless you pass `subgraphs=True`.

## Stream tokens

```python
from langchain_core.messages import AIMessageChunk

for token, metadata in agent.stream("Where is order A-1001?", stream_mode="messages"):
    if isinstance(token, AIMessageChunk):
        print(token.text, end="", flush=True)
```

The stream contains the tokens of every model call that does work or answers,
plus tool results. Agloom's own structured decisions (task analysis, routing,
plans, reviews, and loop assessments) are not streamed.

## Stream Agloom events

`stream_mode="custom"` yields one JSON-compatible dictionary per
[runtime event](../concepts/observability.md) emitted during the run: the
event name under `agloom_event`, the `run_id`, and the event's payload fields.
Forward them to a client as they arrive, for example as server-sent events:

```python
import json


def progress(task: str):
    for event in agent.stream(task, stream_mode="custom"):
        yield f"data: {json.dumps(event)}\n\n"
```

The run-level events `ExecutionStarted` and the final `ExecutionCompleted` (only when the loop completed its objective),
`ExecutionPaused`, `ExecutionTerminated`, `ExecutionFailed`, or `ExecutionCancelled` are delivered
to [observers](../concepts/observability.md), which receive every event as a
typed [`AgentEvent`](../api/observability.md#agloom.AgentEvent). Use an
observer when your code must react to specific events.

## Stream tokens and events together

```python
import json

from langchain_core.messages import AIMessageChunk

for mode, chunk in agent.stream(
    "Where is order A-1001?", stream_mode=["messages", "custom"]
):
    if mode == "messages":
        token, metadata = chunk
        if isinstance(token, AIMessageChunk):
            print(token.text, end="", flush=True)
    else:
        print("\n[event]", json.dumps(chunk))
```

With `subgraphs=True`, items also carry LangGraph namespaces, as in LangGraph:
`(namespace, chunk)` or `(namespace, mode, chunk)`.

## Stream asynchronously

```python
async for token, metadata in agent.astream(
    "Where is order A-1001?", stream_mode="messages"
):
    ...
```

Agents configured with `CapabilityConfig(mcp=...)`, `refresh=`, or
`feedback=` must use `astream`; `stream` raises `ConfigurationError`.

## Stream checkpointed runs

With a checkpointer, pass the thread in `config`. A stream that reaches a
pause (an approval, a reconciliation, a tool-call review, a breakpoint, or a
loop pause) ends without raising; inspect the pending interrupts and resume:

```python
config = {"configurable": {"thread_id": "acme:ticket-4711"}}
for _ in agent.stream("Refund order A-1042 in full.", config, stream_mode="custom"):
    pass
pending = agent.get_state(config).interrupts
if pending:
    print(pending[0].value)
```

Additional keyword arguments of `stream` are passed to LangGraph, and
`context=` passes LangGraph runtime context to tools and middleware.

## Stream inside LCEL compositions

An agent is a LangChain runnable. When you stream a chain that contains it,
the agent emits its final answer as one chunk; stream the agent itself with
`stream_mode="messages"` when you need its tokens.

```python
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import RunnableLambda

chain = RunnableLambda(lambda request: request["question"]) | agent | StrOutputParser()
print(chain.invoke({"question": "Where is order A-1002?"}))
```

## Expected result

Tokens print as the model generates them, and event dictionaries such as
`{"agloom_event": "TopologySelected", "run_id": "...", ...}` arrive as Agloom
decides. Cancelling the stream (for example when the client disconnects)
stops the run and reports `ExecutionCancelled` to observers.
If you stop reading early, call `close()` on `stream()` or await `aclose()`
on `astream()`. You can also use `contextlib.closing` or `contextlib.aclosing`
to do this when leaving a block.

??? example "examples/22_streaming.py"

    ```python
    --8<-- "examples/22_streaming.py"
    ```

## Related

- [Observability](../concepts/observability.md): the event catalog and observers.
- [Human-in-the-loop and resume](human-in-the-loop.md): pauses and resume.
- [Agent API](../api/agent.md#agloom.Agent).
