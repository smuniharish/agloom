# Observability stack

A local OpenTelemetry Collector, Prometheus, Grafana, and Langfuse stack for
the Agloom reference applications. Each application records through
`agloom.Telemetry` and exports OTLP to the Collector. Prometheus scrapes the
Collector, Grafana shows the provisioned **Agloom Runtime** dashboard, and
Langfuse receives traces from `LangfuseObserver`.

```mermaid
flowchart LR
    apps["Agloom applications<br/>Telemetry + OpenTelemetryObserver"] -- "OTLP gRPC :4317" --> collector["OpenTelemetry Collector"]
    collector -- "/metrics :8889" --> prometheus["Prometheus"]
    prometheus --> grafana["Grafana"]
    apps -- "LangfuseObserver" --> langfuse["Langfuse"]
```

| Service | URL |
|---|---|
| Grafana | <http://localhost:3001> |
| Prometheus | <http://localhost:9090> |
| Langfuse | <http://localhost:3000> |
| Collector OTLP gRPC | `localhost:4317` |

## Start the stack

1. Copy the repository's `.env.example` to `.env` and replace every
   `replace-with-...` value in the "Self-hosted observability stack" section
   with a unique secret. `LANGFUSE_ENCRYPTION_KEY` must be 64 hexadecimal
   characters (`openssl rand -hex 32`).
2. Start the stack from the repository root:

   ```bash
   podman compose --env-file .env -f examples/observability/compose.yaml up -d
   ```

   Podman is the preferred workflow; `docker compose` accepts the same arguments.

3. Sign in to Langfuse with `LANGFUSE_INIT_USER_EMAIL` and
   `LANGFUSE_INIT_USER_PASSWORD`. The project keys `LANGFUSE_PUBLIC_KEY` and
   `LANGFUSE_SECRET_KEY` are provisioned on first start.

The `apps` profile also builds and runs the Enterprise Agent Workbench backend
with OTLP export and Langfuse tracing enabled. Feedback resolution is disabled
unless you add a unique `REVIEW_TOKEN` to the untracked `.env` file. Keep the
token on the server; don't put it in frontend configuration.

```bash
podman compose --env-file .env -f examples/observability/compose.yaml --profile apps up -d --build
```

The Engineering Evidence and Compliance app and the Project Engineering Studio
join this stack's
`agloom-observability_default` network from their own Compose files and export
to `http://otel-collector:4317`, so start this stack first. An application
running directly on the host exports to `http://localhost:4317` with
`OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317` and
`OTEL_EXPORTER_OTLP_INSECURE=true`.

## Metrics and alerts

Every application exports the metrics documented in
[Observability](https://agloom.readthedocs.io/en/latest/concepts/observability/),
such as `agloom.executions`, which Prometheus stores as
`agloom_executions_total`. The Collector turns each application's
`service.name` into the `job` label and its `service.instance.id` into the
`instance` label, so an API and its worker report under one job. Attributes
are bounded: there are no run, user, or tool labels. The dashboard groups the
metrics into runtime, Policy Manager, Loop Engineering, and worker panels and
can be filtered by application.

The Collector's trace pipeline uses the `debug` exporter. Replace it in
`otel-collector/config.yaml` with the OTLP exporter of your tracing backend to
keep the Agloom spans.

`prometheus/alerts.yml` defines these alerts:

| Alert | Fires when |
|---|---|
| `AgloomCollectorDown` | Prometheus cannot scrape the Collector for 2 minutes. |
| `AgloomExecutionFailureRatioHigh` | More than 5% of at least 20 executions fail within 10 minutes. |
| `AgloomConsequentialActionFailed` | A consequential action failed. Its outcome is unknown, so reconcile it in the agentbarrier store before it can run again. |
| `AgloomPolicyDenialsHigh` | The agent keeps requesting tools that the policy denies. |
| `AgloomWorkerTimeoutsHigh` | At least 5 workers time out within 15 minutes. |
| `AgloomLoopsStopWithoutObjective` | More than 25% of loops stop on budgets, stagnation, or oscillation. |

Langfuse's ClickHouse, Redis, PostgreSQL, and MinIO services use the versions
that Langfuse pins in its own Compose file.
