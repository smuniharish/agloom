# Observability

Every decision an agent makes is an **event**: which capabilities were routed,
which execution mode was chosen and why, which tool calls were denied or
approved, how each loop iteration was judged, and how the run ended. Observers
turn those events into logs, metrics, and traces.

![Observability flow](../../assets/diagrams/observability-flow-light.png#only-light)
![Observability flow](../../assets/diagrams/observability-flow-dark.png#only-dark)

## Observers

Pass observers in `ObservabilityConfig(observers=...)`. An observer is any
callable that accepts an [`AgentEvent`](../../api/observability.md#agloom.AgentEvent),
or an [`Observer`](../../api/observability.md#agloom.Observer) subclass, which
can also contribute LangChain callback handlers.

```python
import os

from agloom import (
    AgentConfig,
    LangfuseObserver,
    LoggingObserver,
    ObservabilityConfig,
    Telemetry,
    TelemetryConfig,
    create_agent,
)

telemetry = Telemetry(
    TelemetryConfig(
        service_name="support-agent",
        otlp_endpoint=os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"],
        otlp_insecure=True,
    )
)

agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        observability=ObservabilityConfig(
            observers=[
                LoggingObserver(),
                telemetry.observer(),
                LangfuseObserver(
                    public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
                    secret_key=os.environ["LANGFUSE_SECRET_KEY"],
                    base_url=os.environ["LANGFUSE_BASE_URL"],
                ),
                lambda event: print(event.name, dict(event.payload)),
            ]
        ),
    )
)
try:
    agent.invoke("Where is order A-1001?")
finally:
    agent.close()  # flush and stop the agent's observers
    telemetry.shutdown()  # the application owns the providers
```

| Observer | Output |
|---|---|
| [`LoggingObserver`](../../api/observability.md#agloom.LoggingObserver) | One structured log record per event with structlog; failures and denials at warning level |
| [`OpenTelemetryObserver`](../../api/observability.md#agloom.OpenTelemetryObserver) | Payload-free execution and event spans plus execution, event, policy, loop, and worker metrics |
| [`LangfuseObserver`](../../api/observability.md#agloom.LangfuseObserver) | Events grouped into one Langfuse trace per run, plus LangChain callback tracing of every model, tool, and graph call |
| Any callable | Whatever you need: forward to your telemetry, assert in tests |

Observers are isolated: an observer that raises is logged on the
`agloom.observability` logger and skipped, and never changes the outcome of a
run. Call `agent.flush()` to flush telemetry and `agent.close()` on shutdown.

## OpenTelemetry

OpenTelemetry is Agloom's only metrics and tracing instrumentation. The API,
SDK, and OTLP gRPC exporter are regular dependencies, so no extra is needed.
Prometheus, Grafana, Jaeger, Tempo, or any other OTLP backend receives the
data through an exporter or an OpenTelemetry Collector.

```mermaid
flowchart LR
    events["Agloom runtime events"] --> observer["OpenTelemetryObserver"]
    observer --> providers["Tracer and meter providers"]
    providers -- "OTLP" --> collector["OpenTelemetry Collector"]
    collector --> prometheus["Prometheus"]
    collector --> traces["Tracing backend"]
```

There are two ways to provide the providers:

- **Agloom-built providers.** [`Telemetry`](../../api/observability.md#agloom.Telemetry)
  creates a tracer provider and a meter provider from a
  [`TelemetryConfig`](../../api/observability.md#agloom.TelemetryConfig):
  the service name and version, bounded resource attributes, an optional OTLP
  gRPC endpoint with secret headers, export interval and timeout, a
  parent-based trace sampling ratio, and extra metric readers or span
  processors (for example an `InMemoryMetricReader` in tests). The providers
  are **never installed globally**, so a host's own providers are untouched.
  Pass `telemetry.observer()` to as many agents as you like; they share the
  providers safely across threads and event loops. `telemetry.force_flush()`
  exports pending data and `telemetry.shutdown()` (or a `with` block) flushes
  and releases the exporters once; the agents never shut them down.
- **Host-owned providers.** When the application already configures
  OpenTelemetry, pass `OpenTelemetryObserver()` to use the current global
  providers, or pass `tracer_provider=`/`meter_provider=` (or `tracer=`/`meter=`)
  explicitly. Without an SDK provider, the API's no-op implementation is used.

Exporter failures are logged by the OpenTelemetry SDK and never reach agent
execution.

Each run gets an `agloom.execution` span, from `ExecutionStarted` to its
completion, failure (status `ERROR`), cancellation, or pause, and every event
becomes an `agloom.event` child span. The execution span nests under the span
that is current when the run starts, such as an HTTP or A2A server span, so a
trace continues across agents. Event payloads are never exported. The observer
records these metrics:

| Instrument | Kind | Attributes |
|---|---|---|
| `agloom.events` | counter | `agloom.event.name`, `agloom.topology` |
| `agloom.executions` | counter | `agloom.execution.status`, `agloom.topology` |
| `agloom.execution.duration` | histogram (s) | `agloom.execution.status`, `agloom.topology` |
| `agloom.executions.active` | up-down counter | none |
| `agloom.policy.actions` | counter | `agloom.policy.outcome` |
| `agloom.loop.iterations` | counter | `agloom.loop.progress`, `agloom.topology` |
| `agloom.loop.decisions` | counter | `agloom.loop.action` |
| `agloom.loop.terminations` | counter | `agloom.loop.termination_reason` |
| `agloom.workers` | counter | `agloom.worker.status`, `agloom.topology` |
| `agloom.worker.duration` | histogram (s) | `agloom.worker.status`, `agloom.topology` |

Every attribute is bounded. `agloom.execution.status` is `completed`,
`failed`, `cancelled`, or `paused`; `agloom.topology` is the selected
topology, `direct`, or `pending`; `agloom.worker.status` is `completed`,
`failed`, `cancelled`, or `timed_out`. Run ids, user ids, tool names, and
worker names are deliberately not metric attributes, because they are
unbounded or generated by task analysis; they stay in the event payload.
Both duration histograms advise buckets from 0.1 seconds to 30 minutes; a
host-owned meter provider can override them with an OpenTelemetry view.

The observer does not create spans around model calls, tools, or LangGraph
nodes; use `LangfuseObserver` or LangChain tracing for that level of detail.

### Prometheus

Prometheus is a backend, not a second instrumentation. Export OTLP to an
OpenTelemetry Collector whose `prometheus` exporter Prometheus scrapes (as the
repository's [observability stack](#production-stack) does). Names follow the
OpenTelemetry-to-Prometheus conventions: `agloom.executions` becomes
`agloom_executions_total` with the label `agloom_execution_status`,
`agloom.execution.duration` becomes `agloom_execution_duration_seconds`, and
the service name becomes the `job` label.

??? example "examples/23_observability.py"

    ```python
    --8<-- "examples/23_observability.py"
    ```

## Event catalog

Each [`AgentEvent`](../../api/observability.md#agloom.AgentEvent) carries `name` (an
[`EventName`](../../api/observability.md#agloom.EventName)), `agent_id`, `run_id`, a UTC `timestamp`,
`topology` when known, and a read-only, JSON-compatible `payload`. Payloads
never contain prompts, tool arguments, or credentials.

| Event | Emitted when | Payload |
|---|---|---|
| `AgentCreated` | `create_agent` returned the agent | none |
| `ExecutionStarted` | An invocation, stream, or resume started | `resume` |
| `CapabilitiesRouted` | Capabilities were routed for an iteration | `selected`, `available` |
| `TopologySelectionStarted` | Task analysis started | `depth` |
| `TopologySelected` | DIRECT or a topology was chosen, by analysis or by an explicit `pattern`; the event's `topology` is set for topologies | `mode`, `reason`, `missing_capabilities` (count) |
| `DirectExecutionStarted` | DIRECT execution started | none |
| `ExecutionCompleted` | The invocation finished | `iterations` (not reported for streamed runs) |
| `ExecutionPaused` | The invocation paused at an interrupt, also inside an enclosing graph, or LangGraph drained it at a step boundary | `interrupts` (`0` for a drain) |
| `ExecutionFailed` | The invocation failed | `error` (exception type) |
| `ExecutionCancelled` | The invocation was cancelled with `agent.stop()`, by a stream consumer that stopped early, or by `asyncio` cancellation such as a timeout | none |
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
follows `CapabilitiesRouted`; metrics are labelled with the topology either
way. The same events are available as a live stream; see
[Streaming](../how-to/streaming.md#agloom-events).

## Langfuse

Langfuse support is an extra: install it with `pip install "agloom[langfuse]"`.
Without it, creating a `LangfuseObserver` raises `ConfigurationError`.

`LangfuseObserver()` creates a Langfuse client from the standard environment
variables `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `LANGFUSE_BASE_URL`,
or from `public_key`, `secret_key`, and `base_url`, or
uses a `client=` you pass. Events of one invocation share a deterministic trace
derived from the run id; failures are recorded at error level and denials and
cancellations at warning level. Add tenant or application metadata to every
event with `event_metadata=`.

## Explainability

For decision provenance and explanations, pass an
[agxai](https://pypi.org/project/agxai/) runtime with
`ObservabilityConfig(explainability=XAIRuntime(application_id="support"))`. Agloom instruments task
analysis, DIRECT execution, every compiled topology, and the loop evaluator
with it, and exposes the runtime as `agent.xai`. Explainability is opt-in:
without it, nothing is captured. Telemetry and explainability are
separate: OpenTelemetry measures the runtime, agxai records why each decision
was made.

??? example "examples/18_explainability.py"

    ```python
    --8<-- "examples/18_explainability.py"
    ```

## Production stack

The repository's `examples/observability/` directory contains a Docker
Compose stack used by the reference applications:

- an **OpenTelemetry Collector** that receives OTLP from every application;
- **Prometheus**, which scrapes the Collector, with alert rules for an
  unavailable Collector, a high execution failure ratio, failed consequential
  actions (their outcome is unknown and must be reconciled), repeated policy
  denials, worker timeouts, and loops that stop before reaching their
  objective;
- **Grafana** with a provisioned *Agloom Runtime* dashboard (runtime, Policy
  Manager, Loop Engineering, and worker panels) that you can filter by
  application (`job`);
- **Langfuse** for traces.

See [Production deployment](../how-to/production.md#observability).
