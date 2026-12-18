# External integrations

## Integration inventory

- **Models:** the host supplies a LangChain chat model. The numbered examples
  support an OpenAI-compatible endpoint.
- **Remote tools and agents:** the app configures MCP clients and servers.
  A2A support uses the SDK for transport and task lifecycle; the host supplies
  authentication and route access rules.
- **Execution and retrieval:** the ecosystem adapter layer connects vetted
  skills, retrieval, sandbox execution, parsing, feedback, and source refresh
  to the agent runtime. See [Ecosystem packages](../integrations/ecosystem.md).

## Data stores

LangGraph checkpointers preserve conversation and paused execution state.
PostgreSQL and SQLite are the supported durable examples. agentbarrier stores
approval and action records. The Compliance and Studio apps use PostgreSQL;
Studio uses a PostgreSQL-backed job queue and can run the worker separately.

## Credentials and identity

The host supplies credentials through model clients, stores, or telemetry
components. App setup documents list environment variables, not secret
values. Use authenticated identity for checkpoint authorization and enforce
object access in the application. Never put server secrets in frontend builds.

## Reliability and failure behavior

Use async invocation for async-only components such as MCP, and close
app-owned clients and stores at shutdown. Scoping a remote capability limits
availability, not authorization. A consequential action with an unknown
outcome requires reconciliation, even when checkpoint recovery works.

## Observability

Agloom emits structured runtime events. OpenTelemetry sends traces and
metrics to a collector; the local stack exposes Prometheus and Grafana.
Langfuse tracing is opt-in and can include prompts and arguments. See
[OpenTelemetry and Langfuse](../integrations/observability.md).

## Evidence

- `.env.example`, `src/agloom/a2a.py`, `src/agloom/config.py`,
  `src/agloom/observability/telemetry.py`
- `examples/engineering_evidence_compliance/compose.yaml`,
  `examples/project_engineering_studio/compose.yaml`,
  `examples/observability/compose.yaml`
