# Observability

Every decision an agent makes is reported as an **event**: which capabilities
were routed, whether the request ran DIRECT or in a topology and why, which
tool calls were denied or approved, how each loop iteration was judged, and
how the run ended. Observers receive those events and turn them into logs,
metrics, traces, or anything your application needs. This page covers
observers, the event catalog, and explainability. Exporting to OpenTelemetry
backends and Langfuse is covered in
[OpenTelemetry and Langfuse](../integrations/observability.md).

![Observability flow](../assets/diagrams/observability-flow-light.png#only-light)
![Observability flow](../assets/diagrams/observability-flow-dark.png#only-dark)

## Observers

Pass observers in `ObservabilityConfig(observers=[...])`. An observer is an
[`Observer`](../api/observability.md#agloom.Observer) subclass or any callable
that accepts an [`AgentEvent`](../api/observability.md#agloom.AgentEvent).

```python
from agloom import AgentConfig, LoggingObserver, ObservabilityConfig, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        observability=ObservabilityConfig(
            observers=[
                LoggingObserver(),
                lambda event: print(event.name, dict(event.payload)),
            ]
        ),
    )
)
try:
    agent.invoke("Where is order A-1001?")
finally:
    agent.close()  # flush and shut down the agent's observers
```

| Observer | Output |
|---|---|
| [`LoggingObserver`](../api/observability.md#agloom.LoggingObserver) | One structured log record per event with structlog; failures and denials at warning level, everything else at info level |
| [`OpenTelemetryObserver`](../api/observability.md#agloom.OpenTelemetryObserver) | Payload-free execution and event spans, plus execution, event, policy, loop, and worker metrics; usually created with [`Telemetry`](../api/observability.md#agloom.Telemetry)`.observer()` |
| [`LangfuseObserver`](../api/observability.md#agloom.LangfuseObserver) | Events grouped into one Langfuse trace per run, plus LangChain callback tracing of every model, tool, and graph call (requires the `langfuse` extra) |
| Any callable | Whatever you need: forward to your own telemetry, collect events in tests |

Setting up `OpenTelemetryObserver`, `Telemetry`, and `LangfuseObserver` is
described in [OpenTelemetry and Langfuse](../integrations/observability.md).

### Observer guarantees and lifecycle

- **Isolated.** An observer that raises is logged on the
  `agloom.observability` logger and skipped; it never changes the outcome of
  a run. Test your observers, because a broken one fails silently.
- **Inline.** Observers run in the agent's execution path, so keep
  `on_event` fast and buffer slow work for `flush`.
- **Lifecycle.** `agent.flush()` flushes observers and explainability;
  `agent.close()` flushes and then shuts the agent's observers down. Call it
  from your application's shutdown hook. Components you created and passed in,
  such as a `Telemetry` instance, remain yours to shut down.

### Writing an observer

Subclass `Observer` to keep state, contribute LangChain callback handlers, or
flush buffered data:

| Method | Purpose |
|---|---|
| `on_event(event)` | Required. Receives every event in order. |
| `callback_handlers()` | Optional. LangChain callback handlers attached to the agent's runs. |
| `flush()` | Optional. Export buffered data. |
| `shutdown()` | Optional. Release resources; called by `agent.close()`. |

```python
from agloom import AgentEvent, EventName, Observer


class DenialCounter(Observer):
    def __init__(self) -> None:
        self.denials = 0

    def on_event(self, event: AgentEvent) -> None:
        if event.name == EventName.TOOL_CALL_DENIED:
            self.denials += 1
```

The [agloom-extend skill](../integrations/agent-skills/agloom-extend.md)
includes an observer template and a check for these contracts.

## Event catalog

Each [`AgentEvent`](../api/observability.md#agloom.AgentEvent) carries `name`
(an [`EventName`](../api/observability.md#agloom.EventName) value), `agent_id`,
`run_id`, a UTC `timestamp`, `topology` when known, and a read-only,
JSON-compatible `payload`. When an event reports a topology, it is both
`event.topology` and `payload["topology"]`. Payloads never contain prompts,
tool arguments, or credentials.

| Event | Emitted when | Payload |
|---|---|---|
| `AgentCreated` | `create_agent` returned the agent | none |
| `ExecutionStarted` | An invocation, stream, or resume started | `resume`; `parent_run_id` when started inside another Agloom run |
| `CapabilitiesRouted` | Capabilities were routed for an iteration | `selected`, `available` |
| `TopologySelectionStarted` | Task analysis started | `depth` |
| `TopologySelected` | DIRECT or a topology was chosen, by analysis or by an explicit `pattern`; the event's `topology` is set for topologies | `topology` (`None` for DIRECT), `mode`, `reason`, `missing_capabilities` (count), `depth` (`0` for the top-level run) |
| `DirectExecutionStarted` | DIRECT execution started | none |
| `ExecutionCompleted` | The invocation completed its objective | `iterations` (not reported for streamed runs) |
| `ExecutionPaused` | The invocation paused at an interrupt, also inside an enclosing graph, or LangGraph drained it at a step boundary | `interrupts` (`0` for a drain) |
| `ExecutionFailed` | The invocation failed | `error` (exception type, or `LoopFailed` when the controller failed the loop), `termination_reason` for controller failures |
| `ExecutionCancelled` | The invocation was cancelled with `agent.stop()`, by a stream consumer that stopped early, or by `asyncio` cancellation such as a timeout | none |
| `ExecutionTerminated` | The invocation stopped before completing its objective; never reported as `ExecutionCompleted` | `status` (`partial` or `terminated`), `termination_reason`, `iterations` |
| `ToolCallDenied` | A tool call was blocked before it ran: by the policy, because its arguments did not match the tool's schema (`reason` is `InvalidArguments`), or because the tool was not offered for the request (`reason` is `ToolNotOffered`) | `tool`, `reason` |
| `ApprovalRequired` | A consequential tool call is waiting for a reviewer (emitted once per pause) | `tool`, `action_id` |
| `ActionExecuted` | A consequential tool call ran | `tool` |
| `ActionReplayed` | A consequential tool call returned its recorded result | `tool` |
| `ActionFailed` | A consequential tool call raised, so its outcome is unknown until reconciled; calls refused while it awaits reconciliation are reported too when they cannot pause (without a checkpointer, or made by your code) | `tool`, `error`, and `action_id` when known |
| `LoopStarted` | The outer loop started | `loop_id`, `max_iterations` |
| `LoopIterationStarted` | An iteration started | `iteration`, `action` |
| `LoopIterationCompleted` | An iteration was assessed and decided | `loop_id`, `iteration`, `action`, `reason`, `progress_status`, `objective_status` |
| `LoopRefreshed` | Sources were refreshed before the next iteration | `status`, `refreshed` |
| `LoopPaused` | The loop paused for a human | `loop_id`, `iteration`, `reason` |
| `LoopCompleted` | The loop completed its objective | `loop_id`, `iterations`, `termination_reason` |
| `LoopTerminated` | The loop stopped for any other reason | `loop_id`, `iterations`, `termination_reason` |
| `WorkerStarted` | A Supervisor, Swarm, or Blackboard worker started its assignment | `worker`, `node` |
| `WorkerPaused` | The worker paused for an approval, a breakpoint, or an `interrupt` | `worker`, `node`, `duration_seconds` |
| `WorkerResumed` | A paused worker continued when its thread resumed | `worker`, `node` |
| `WorkerCompleted` | The worker returned its result | `worker`, `node`, `duration_seconds` |
| `WorkerFailed` | The worker raised | `worker`, `node`, `duration_seconds`, `error` (exception type) |
| `WorkerCancelled` | The worker stopped because the run was cancelled | `worker`, `node`, `duration_seconds` |
| `WorkerTimedOut` | The worker exceeded `ExecutionLimits.worker_timeout` | `worker`, `node`, `duration_seconds` |

Every worker execution ends in exactly one of `WorkerPaused`,
`WorkerCompleted`, `WorkerFailed`, `WorkerCancelled`, or `WorkerTimedOut`.
A paused worker reports `WorkerResumed` when the same agent resumes its
thread; after a process restart it reports `WorkerStarted` again. Worker
events carry the owning topology.

A typical automatic request that runs DIRECT emits `ExecutionStarted`,
`LoopStarted`, `LoopIterationStarted`, `CapabilitiesRouted`,
`TopologySelectionStarted`, `TopologySelected`, `DirectExecutionStarted`,
`LoopIterationCompleted`, `LoopCompleted`, and `ExecutionCompleted`, in that
order. With an explicit `TopologyConfig(pattern=...)` there is no analysis, so
`TopologySelectionStarted` is skipped and `TopologySelected` (mode `topology`)
follows `CapabilitiesRouted`.

## Events in a stream

The events emitted inside a run are also available live: with
`agent.stream(task, stream_mode="custom")` (or `astream`), each event arrives
as a JSON-compatible dictionary with the event name under `agloom_event`, the
`run_id`, the payload fields, and `topology` when the event reports one. Use
this to forward progress to a client. `ExecutionStarted` and the final
execution event are emitted outside the run, so they reach observers only.
See [Streaming](../guides/streaming.md).

## Explainability

For decision provenance and explanations, pass an
[agxai](https://pypi.org/project/agxai/) runtime with
`ObservabilityConfig(explainability=XAIRuntime(application_id="support"))`.
Agloom instruments task analysis, DIRECT execution, every topology, and the
loop evaluator with it, and exposes the runtime as `agent.xai`.
Explainability is opt-in: without it, nothing is captured. Telemetry and
explainability are separate: observers measure the runtime, agxai records why
each decision was made.

??? example "examples/18_explainability.py"

    ```python
    --8<-- "examples/18_explainability.py"
    ```
