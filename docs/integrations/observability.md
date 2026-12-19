# OpenTelemetry and Langfuse

This page shows how to export Agloom's [runtime events](../concepts/observability.md)
to OpenTelemetry backends (Prometheus, Grafana, Jaeger, Tempo, or any OTLP
receiver) and to Langfuse, and describes the ready-made stack in
`examples/observability/`.

| Backend | Observer | Install |
|---|---|---|
| OpenTelemetry (traces and metrics) | [`OpenTelemetryObserver`](../api/observability.md#agloom.OpenTelemetryObserver), usually through [`Telemetry`](../api/observability.md#agloom.Telemetry) | Included: the OpenTelemetry API, SDK, and OTLP gRPC exporter are core dependencies |
| Langfuse (traces) | [`LangfuseObserver`](../api/observability.md#agloom.LangfuseObserver) | `pip install "agloom[langfuse]"` |

## OpenTelemetry

OpenTelemetry is Agloom's metrics and tracing instrumentation. Backends such as
Prometheus receive the data through an exporter or an OpenTelemetry Collector.
The observer records events through tracer and meter providers. You can route
metrics and traces to different backends without changing the agent.

### Agloom-built providers

[`Telemetry`](../api/observability.md#agloom.Telemetry) creates a tracer
provider and a meter provider from a
[`TelemetryConfig`](../api/observability.md#agloom.TelemetryConfig). Create
one per process and pass `telemetry.observer()` to every agent:

```python
import os

from agloom import (
    AgentConfig,
    ObservabilityConfig,
    Telemetry,
    TelemetryConfig,
    create_agent,
)

telemetry = Telemetry(
    TelemetryConfig(
        service_name="support-agent",
        service_version="1.4.0",
        resource_attributes={"deployment.environment": "production"},
        otlp_endpoint=os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"],
        otlp_insecure=True,
    )
)
agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        observability=ObservabilityConfig(observers=[telemetry.observer()]),
    )
)
try:
    agent.invoke("Where is order A-1001?")
finally:
    try:
        agent.close()
    finally:
        telemetry.shutdown()  # the application owns the providers
```

| `TelemetryConfig` field | Default | Purpose |
|---|---|---|
| `service_name` | `"agloom"` | The `service.name` resource attribute |
| `service_version` | `None` | The `service.version` resource attribute |
| `resource_attributes` | `{}` | Additional resource attributes, such as `deployment.environment` or `service.instance.id` |
| `otlp_endpoint` | `None` | OTLP gRPC endpoint of a Collector or backend; without it no exporter is created |
| `otlp_insecure` | `False` | Use a plaintext OTLP connection |
| `otlp_headers` | `{}` | OTLP request headers such as tokens; kept as secrets, never in `repr` or serialization |
| `export_interval_seconds` | `10.0` | Metric export interval |
| `export_timeout_seconds` | `10.0` | Per-export timeout for metrics and spans |
| `trace_sample_ratio` | `1.0` | Ratio of root traces sampled; child spans follow their parent |
| `metric_readers` | `()` | Extra metric readers, for example an `InMemoryMetricReader` in tests |
| `span_processors` | `()` | Extra span processors |

The providers are **never installed globally**, so a host's own providers are
untouched. One `Telemetry` can serve many agents across threads and event
loops. `telemetry.force_flush()` attempts both providers and returns `False`
and logs to `agloom.observability` if either fails.
`telemetry.shutdown()` (or a `with` block) attempts to flush and release both
providers once; agents never shut them down. It propagates provider exceptions
after both attempts, as an `ExceptionGroup` in tracer-then-meter order if both
raise. Later shutdown calls do nothing, even if an earlier call raised.
Exporter failures during agent execution are logged by the OpenTelemetry SDK.

The lifecycle methods are synchronous. Async hosts can register
`telemetry.shutdown` with `AsyncExitStack.callback()`, or use
`await asyncio.to_thread(telemetry.shutdown)` if shutdown must not block the
event loop.

`agent.close()` still shuts down its observers if explainability flushing
fails and propagates that error. The application must separately close any
`XAIRuntime` it supplied.

### Host-owned providers

When your application already configures OpenTelemetry, pass
`OpenTelemetryObserver()` to use the current global providers, or pass
`tracer_provider=`/`meter_provider=` (or `tracer=`/`meter=`) explicitly.
Without an SDK provider, the API's no-op implementation is used and nothing
is emitted.

### Spans

Each run gets an `agloom.execution` span, from `ExecutionStarted` to its
completion, failure (status `ERROR`), cancellation, or pause, and every event
becomes an `agloom.event` child span. The execution span nests under the span
that is current when the run starts, such as an HTTP or
[A2A server span](a2a.md#a2a-tracing), so a trace continues across agents. An
agent invoked inside another Agloom run, for example from a tool, nests under
the calling run's `agloom.execution` span and records its run identifier as
`agloom.parent_run.id`.
Spans carry the event name, agent and run identifiers, and topology; event
payloads are never exported.

The observer does not create spans around individual model calls, tools, or
graph steps; use `LangfuseObserver` or LangChain tracing for that level of
detail.

### Metrics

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

Every attribute is bounded:

| Attribute | Values |
|---|---|
| `agloom.execution.status` | `completed`, `failed`, `cancelled`, `paused` |
| `agloom.topology` | The selected topology, `direct`, or `pending` |
| `agloom.policy.outcome` | `denied`, `approval_required`, `executed`, `replayed`, `failed` |
| `agloom.worker.status` | `completed`, `failed`, `cancelled`, `timed_out` |
| `agloom.loop.progress`, `agloom.loop.action`, `agloom.loop.termination_reason` | The Loop Engineering enum values, or `unknown` |

Run ids, user ids, tool names, and worker names are deliberately not metric
attributes, because they are unbounded or generated by task analysis; they
stay in the event payload. Both duration histograms advise buckets from 0.1
seconds to 30 minutes; a host-owned meter provider can override them with an
OpenTelemetry view.

### Prometheus

Prometheus is a backend, not a second instrumentation. Export OTLP to an
OpenTelemetry Collector whose `prometheus` exporter Prometheus scrapes, as the
[example stack](#example-stack) does. Names follow the
OpenTelemetry-to-Prometheus conventions: `agloom.executions` becomes
`agloom_executions_total` with the label `agloom_execution_status`,
`agloom.execution.duration` becomes `agloom_execution_duration_seconds`, and
the service name becomes the `job` label.

??? example "examples/23_observability.py"

    ```python
    --8<-- "examples/23_observability.py"
    ```

## Langfuse

Install the extra with `pip install "agloom[langfuse]"`. Without it, creating
a `LangfuseObserver` raises [`ConfigurationError`](../api/errors.md#agloom.ConfigurationError).

```python
import os

from agloom import AgentConfig, LangfuseObserver, ObservabilityConfig, create_agent

langfuse = LangfuseObserver(
    public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
    secret_key=os.environ["LANGFUSE_SECRET_KEY"],
    base_url=os.environ["LANGFUSE_BASE_URL"],
    event_metadata={"tenant": "acme"},
)
agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        observability=ObservabilityConfig(observers=[langfuse]),
    )
)
```

| Option | Effect |
|---|---|
| No arguments | The Langfuse client is created from `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `LANGFUSE_BASE_URL` |
| Keyword arguments such as `public_key`, `secret_key`, `base_url` | Passed to `langfuse.Langfuse` |
| `client=` | Use an existing Langfuse client (cannot be combined with client keyword arguments) |
| `callback_handler=` | Use an existing LangChain `CallbackHandler`; pass one that matches your client when it targets another project |
| `event_metadata=` | Metadata added to every recorded event; do not put prompts, tool arguments, or credentials in it |

Events of one invocation share a deterministic trace derived from the run id.
Failures are recorded at error level, and denials and cancellations at warning
level. The observer's LangChain callback handler also traces every model,
tool, and graph call, so Langfuse traces contain prompts and tool arguments:
apply your data-retention rules.

## Example stack

The repository's
[`examples/observability/`](https://github.com/smuniharish/agloom/tree/master/examples/observability)
directory contains a Compose stack (`compose.yaml`) for local development and
the reference applications:

| Service | Address | Role |
|---|---|---|
| OpenTelemetry Collector | `localhost:4317` (OTLP gRPC) | Receives OTLP from every application; its `prometheus` exporter is scraped by Prometheus |
| Prometheus | <http://localhost:9090> | Stores metrics and evaluates the alert rules in `prometheus/alerts.yml` |
| Grafana | <http://localhost:3001> | Provisioned *Agloom Runtime* dashboard with runtime, Policy Manager, Loop Engineering, and worker panels, filterable by application (`job`) |
| Langfuse | <http://localhost:3000> | Receives traces from `LangfuseObserver` |

Copy the repository's `.env.example` to `.env`, replace every
`replace-with-...` value for the observability stack with a unique secret
(`LANGFUSE_ENCRYPTION_KEY` must be 64 hexadecimal characters, for example from
`openssl rand -hex 32`), and start the stack from the repository root:

```bash
podman compose --env-file .env -f examples/observability/compose.yaml up -d
```

With Docker, run the same command with `docker compose`.

An application running on the host exports to it with
`OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317` and
`OTEL_EXPORTER_OTLP_INSECURE=true`, and points Langfuse at
`LANGFUSE_BASE_URL=http://localhost:3000` with the provisioned
`LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`.

The alert rules cover:

| Alert | Fires when |
|---|---|
| `AgloomCollectorDown` | Prometheus cannot scrape the Collector for 2 minutes |
| `AgloomExecutionFailureRatioHigh` | More than 5% of at least 20 executions fail within 10 minutes |
| `AgloomConsequentialActionFailed` | A consequential action failed; its outcome is unknown until reconciled |
| `AgloomPolicyDenialsHigh` | The agent keeps requesting tools that the policy denies |
| `AgloomWorkerTimeoutsHigh` | At least 5 workers time out within 15 minutes |
| `AgloomLoopsStopWithoutObjective` | More than 25% of loops stop on budgets, stagnation, or oscillation |

The Collector's trace pipeline uses the `debug` exporter; replace it in
`otel-collector/config.yaml` with the OTLP exporter of your tracing backend to
keep Agloom spans. The stack's README in that directory describes the
reference applications that join it. For production guidance, see
[Production deployment](../guides/production.md).
