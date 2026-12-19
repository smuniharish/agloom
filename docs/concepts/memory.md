# Memory and checkpoints

Agloom persists runs through a LangGraph
[checkpointer](https://docs.langchain.com/oss/python/langgraph/persistence).
With a checkpointer, an agent keeps conversation memory per `thread_id`, can
pause for a human and resume later, and recovers from a crash without
repeating completed work. Without one, every invocation is independent and
nothing is stored.

## Enabling checkpoints

Pass the checkpointer and an `authorizer` in
[`CheckpointConfig`](../api/agent.md#agloom.CheckpointConfig), then invoke with
a `thread_id`:

```python
from langgraph.checkpoint.memory import InMemorySaver

from agloom import AgentConfig, CheckpointConfig, create_agent


def can_access(thread_id: str) -> bool:
    return thread_id.startswith(f"{current_user.id}:")


agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        checkpoint=CheckpointConfig(checkpointer=InMemorySaver(), authorizer=can_access),
    )
)
config = {"configurable": {"thread_id": f"{current_user.id}:support-42"}}
agent.invoke("My order arrived damaged.", config)
```

| `CheckpointConfig` field | Purpose |
|---|---|
| `checkpointer` | A LangGraph checkpointer; `None` disables persistence |
| `authorizer` | `Callable[[str], bool]` that decides whether the caller may access a thread; required with a checkpointer |
| `interrupt_before`, `interrupt_after` | Breakpoints; require a checkpointer and an explicit topology pattern. See [Human-in-the-loop](../guides/human-in-the-loop.md) |

Invalid combinations, such as a checkpointer without an authorizer, raise
pydantic's `ValidationError` when the config is created.

## Thread authorization

A checkpointed thread holds the conversation and every pending decision, so
access is checked on every call. With a checkpointer, `invoke`, `stream`,
`resume`, `get_state`, and their async variants require a non-empty
`configurable.thread_id`, and the call raises
[`ConfigurationError`](../api/errors.md#agloom.ConfigurationError) when the
`authorizer` returns `False`. Derive thread IDs from the authenticated
principal, as above, so one user cannot read or resume another user's thread.
`get_state` and `resume` without a checkpointer also raise
`ConfigurationError`.

## Conversation memory

On a thread, the messages of earlier turns are restored and the new input is
appended to them. Send only the new message on each turn:

```python
agent.invoke("My order arrived damaged.", config)
agent.invoke("Can you refund it instead?", config)  # sees the first turn
```

Use a new `thread_id` to start a fresh conversation. `agent.get_state(config)`
returns the thread's LangGraph `StateSnapshot`.

## Pause and resume

A run on a checkpointed thread can pause for a policy approval, a
reconciliation, a tool-call review, a breakpoint, or a Loop Engineering
pause. `invoke` raises
[`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused) with
`.interrupts` and `.thread_id`; `invoke_loop` returns a
[`LoopResult`](../api/loop.md#agloom.LoopResult) whose `paused` is `True`.
Resume with `agent.resume(ResumeRequest(config=config, value=value))` (or `aresume`):

```python
from agloom import ResumeRequest

from agloom import ExecutionPaused

try:
    agent.invoke("Refund order 1042.", config)
except ExecutionPaused as paused:
    show_to_reviewer(paused.interrupts)
    agent.resume(ResumeRequest(config=config, value=True))  # the reviewer's decision
```

`resume` delivers `value` to the pending interrupts. A run stopped at a
breakpoint, by a crash, or by cancellation continues from its last checkpoint.
`resume` raises `ConfigurationError` when the thread has nothing to resume.
The [Human-in-the-loop guide](../guides/human-in-the-loop.md) covers each
pause kind, the values each one accepts, and agents embedded in another graph.

## What a checkpoint preserves

- **Completed work.** Each Loop Engineering iteration and each evaluation is a
  checkpointed step. A resumed run does not repeat completed iterations,
  steps, or tool calls, and does not emit their events again.
- **The plan.** The routed capabilities and the selected topology are recorded
  once per execution. A resumed run continues the plan it paused in, at every
  recursion depth, instead of analyzing the task again.
- **Budgets.** Tool calls that finished before a pause or crash stay counted
  against the [loop budgets](limits.md#loop-budgets); active time is counted
  from the resume, and time spent waiting is never counted. Resuming starts a
  new invocation with a fresh [recursion](limits.md#recursion) budget.

## Long-running work

Agloom has no built-in job runner: run long tasks in your own worker process
or job queue, with a durable checkpointer, and resume the thread from any
process that shares it. See the
[background execution](../guides/production.md#background-execution)
section of the production guide.

- **Progress.** Stream with `astream(..., stream_mode="custom")` to receive
  Agloom's execution events as they happen; see
  [Streaming](../guides/streaming.md).
- **Workers.** Supervisor, Swarm, and Blackboard workers emit
  `WorkerStarted`, `WorkerPaused`, `WorkerResumed`, `WorkerCompleted`,
  `WorkerFailed`, `WorkerCancelled`, and `WorkerTimedOut` events. A worker
  resumed by the same agent instance emits `WorkerResumed`; after a process
  restart it emits `WorkerStarted`. See
  [Topologies](topologies.md#workers) and the
  [event catalog](observability.md#event-catalog).
- **Cancellation.** `agent.stop()` cooperatively cancels the agent's active
  runs, which raise
  [`CancellationError`](../api/errors.md#agloom.CancellationError). With a
  checkpointer, a cancelled run can be resumed later.
- **Time limits.** Bound the run with `LoopPolicy.max_duration` and each worker
  with `ExecutionLimits.worker_timeout`; see [Limits](limits.md).

## Context management

Long threads grow beyond a model's context window. Add
[`context_middleware`](../api/integrations.md#agloom.context_middleware),
backed by ContextSage, to summarize older messages in every tool-capable
agent:

```python
from agloom import AgentConfig, context_middleware
from agloom.integrations import ContextMiddlewareConfig

config = AgentConfig(
    model=model,
    tools=tools,
    middleware=[
        context_middleware(ContextMiddlewareConfig(model=model, context_tokens=128_000))
    ],
)
```

See [Middleware](../integrations/middleware.md#contextsage) for the options.

## Serialization

Agloom stores only JSON-compatible values in checkpoints, so they load under
LangGraph's strict msgpack deserialization allowlist. Set
`LANGGRAPH_STRICT_MSGPACK=true` in production; values that your own tools or
state put into a checkpoint must then be JSON-compatible too.

## Checkpointer backends

| Backend | Install | Use |
|---|---|---|
| `InMemorySaver` (`langgraph.checkpoint.memory`) | Included | Tests and development; state is lost when the process exits |
| `SqliteSaver`, `AsyncSqliteSaver` (`langgraph.checkpoint.sqlite`) | `pip install "agloom[sqlite]"` | Single-process durable storage |
| `PostgresSaver`, `AsyncPostgresSaver` (`langgraph.checkpoint.postgres`) | `pip install "agloom[postgres]"` | Production and multi-process deployments |

Agloom is tested with SQLite and PostgreSQL for durable storage. Other
LangGraph checkpointers implement the same interface but are not validated.
Use the async savers with the async API (`ainvoke`, `aresume`), which agents
with MCP servers, capability refresh, or feedback require.

??? example "examples/21_checkpoint_resume.py"

    ```python
    --8<-- "examples/21_checkpoint_resume.py"
    ```

??? example "examples/34_loop_checkpoint_resume.py"

    ```python
    --8<-- "examples/34_loop_checkpoint_resume.py"
    ```

??? example "examples/47_postgres_checkpointer.py"

    ```python
    --8<-- "examples/47_postgres_checkpointer.py"
    ```
