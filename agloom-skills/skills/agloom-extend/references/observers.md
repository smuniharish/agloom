# Observers

An observer receives every Agloom runtime event. Subclass `agloom.Observer`:

```python
from agloom import AgentEvent, Observer


class QueueObserver(Observer):
    def __init__(self, queue) -> None:
        self._queue = queue

    def on_event(self, event: AgentEvent) -> None:
        self._queue.put_nowait({"event": str(event.name), "run_id": event.run_id})

    def flush(self) -> None:
        self._queue.join()

    def shutdown(self) -> None:
        self.flush()
```

A plain callable `(event) -> None` also works in
`ObservabilityConfig(observers=[...])`; Agloom
wraps it. Write a class when the sink needs `flush` or `shutdown`.

## The contract

| Member | Required | Notes |
|---|---|---|
| `on_event(event)` | Yes | Runs inline. Keep it fast and non-blocking. |
| `callback_handlers` | No | A tuple of LangChain `BaseCallbackHandler`s attached to every model, tool, and graph run. Default `()`. |
| `flush()` | No | Send buffered telemetry. Called by `agent.flush()`. |
| `shutdown()` | No | Flush and release resources. Called by `agent.close()`, in reverse registration order. Make it idempotent. |

Agloom isolates failures: an exception in any member is logged on the
`agloom.observability` logger with its traceback, and the other observers
still receive the event. The run's result never changes.

## Events

`AgentEvent` fields: `name` (an `EventName`), `agent_id`, `run_id`,
`topology`, `timestamp`, and `payload` (a read-only mapping).

| Group | Events |
|---|---|
| Lifecycle | `AGENT_CREATED`, `EXECUTION_STARTED`, `EXECUTION_COMPLETED`, `EXECUTION_PAUSED`, `EXECUTION_FAILED`, `EXECUTION_CANCELLED` |
| Selection | `CAPABILITIES_ROUTED`, `TOPOLOGY_SELECTION_STARTED`, `TOPOLOGY_SELECTED`, `DIRECT_EXECUTION_STARTED` |
| Policy | `TOOL_CALL_DENIED`, `APPROVAL_REQUIRED`, `ACTION_EXECUTED`, `ACTION_REPLAYED`, `ACTION_FAILED` |
| Loops | `LOOP_STARTED`, `LOOP_ITERATION_STARTED`, `LOOP_ITERATION_COMPLETED`, `LOOP_REFRESHED`, `LOOP_PAUSED`, `LOOP_COMPLETED`, `LOOP_TERMINATED` |
| Workers | `WORKER_STARTED`, `WORKER_PAUSED`, `WORKER_RESUMED`, `WORKER_COMPLETED`, `WORKER_FAILED`, `WORKER_CANCELLED`, `WORKER_TIMED_OUT` |

Payloads hold counts, names, durations, reasons, and error types. They never
hold prompts, model output, tool arguments, or credentials. Key on
`str(event.name)` rather than the enum when the sink is outside Python.

## Callback handlers

Return LangChain callback handlers from `callback_handlers` to trace model,
tool, and graph calls. Agloom attaches them to every run; do not also pass
them in `config["callbacks"]`, or calls are traced twice.

## Shipping

- Buffer in `on_event` and send in `flush`, or hand off to a background
  thread. Never make a network call inline.
- Bound the buffer. Drop or sample when it is full rather than block the agent.
- Call `agent.close()` from the application's shutdown hook, or buffered
  events are lost.
- Test with `assets/test_observer.py` and
  `python scripts/check_extension.py module:factory`.
