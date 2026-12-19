# Deploy to production

This guide covers what an Agloom deployment needs beyond development: durable
checkpoints and policy state, thread authorization, the async API,
cancellation, limits, telemetry, secrets, and scaling. Agloom runs inside your
application; it is a library, not a service.

**Goal:** agents that survive restarts, isolate tenants, run side effects
at most once per business key, and report what they do.

## Prerequisites

- Agloom with the PostgreSQL extra. It includes psycopg's bundled libpq, so
  the system PostgreSQL client library is not required:

    ```bash
    pip install "agloom[postgres]"
    ```

- A PostgreSQL database. SQLite and PostgreSQL are the validated storage
  backends for checkpoints and policy stores; use SQLite only for a single
  node.
- Python 3.12 to 3.14.

## Deployment shape

| Component | Role |
| --- | --- |
| API processes | Authenticate users, accept requests, and enqueue runs or answer short requests directly |
| Worker processes | Build agents once and execute runs from a durable job queue |
| PostgreSQL | LangGraph checkpoints, the agentbarrier policy store, and the job queue |
| Observability stack | OpenTelemetry Collector, metrics, traces, and structured logs |

Workers are stateless apart from the database: any worker can continue any
thread, so you scale by adding workers.

## Create agents once per process

- Create each agent once at startup and share it across requests; agents are
  safe to use concurrently.
- Create separate agents when tools, policies, or system prompts differ, for
  example per tenant tier. Never share a tenant-specific capability registry,
  authorizer, or policy identity across tenants.
- On shutdown, call `agent.close()` to flush telemetry and shut its observers
  down (`agent.flush()` only flushes). Close the components you own yourself:
  the MCP runtime, policy stores, checkpointer connections, and `Telemetry`.

## Use the async API

Use `ainvoke`, `ainvoke_loop`, `astream`, `aresume`, and `aget_state` in async
servers. Agents configured with `CapabilityConfig(mcp=...)`, `refresh=`, or
`feedback=`, and agents with A2A client tools, require them: the synchronous
methods raise [`ConfigurationError`](../api/errors.md#agloom.ConfigurationError).

On Windows, psycopg's async connections need a selector event loop:
`asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)`.

## Set up durable state

Create or upgrade the schemas once per deployment, before workers start:

```python
import os

from agentbarrier.runtime import PostgresRuntimeStore
from langgraph.checkpoint.postgres import PostgresSaver

database_url = os.environ["DATABASE_URL"]
with PostgresSaver.from_conn_string(database_url) as checkpointer:
    checkpointer.setup()
PostgresRuntimeStore(
    database_url, schema="agentbarrier", create_schema=True, migrate=True
).close()
```

At run time, give agents an async checkpointer, an authorizer, and a policy
backed by the same database:

```python
import os
from contextvars import ContextVar

from agentbarrier.runtime import PostgresRuntimeStore
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from agloom import AgentConfig, CheckpointConfig, PolicyManager, create_agent

current_tenant: ContextVar[str | None] = ContextVar("current_tenant", default=None)


def authorize(thread_id: str) -> bool:
    """Admit only threads that belong to the tenant of the current request."""
    tenant = current_tenant.get()
    return tenant is not None and thread_id.startswith(f"{tenant}:")


async def serve() -> None:
    database_url = os.environ["DATABASE_URL"]
    store = PostgresRuntimeStore(database_url, schema="agentbarrier")
    try:
        async with AsyncPostgresSaver.from_conn_string(database_url) as checkpointer:
            agent = create_agent(
                AgentConfig(
                    model=model,
                    tools=[lookup_order, refund_order],
                    policy=PolicyManager(
                        policy="policies/support.json",
                        store=store,
                        consequential={"refund_order": "request_id"},
                        namespace="support-agent",
                        organization_id="acme",
                    ),
                    checkpoint=CheckpointConfig(
                        checkpointer=checkpointer, authorizer=authorize
                    ),
                )
            )
            current_tenant.set("acme")  # set from the authenticated request
            answer = await agent.ainvoke(
                "Where is order A-1001?", {"configurable": {"thread_id": "acme:run-42"}}
            )
            print(answer.content)
            agent.close()
    finally:
        store.close()
```

- **Checkpoints.** See [Memory and checkpoints](../concepts/memory.md) for
  what a thread stores and how resume works.
- **Policy store.** Any number of processes can share one
  `PostgresRuntimeStore`: action binding, execution claims, limits, and audit
  receipts are serialized per schema. Set `namespace` (the service) and
  `organization_id` (the tenant) on every `PolicyManager`.
- **Strict serialization.** Agloom checkpoints contain only JSON-compatible
  values and LangChain messages. Set `LANGGRAPH_STRICT_MSGPACK=true` and keep
  your own checkpointed state JSON-friendly.

??? example "examples/47_postgres_checkpointer.py"

    ```python
    --8<-- "examples/47_postgres_checkpointer.py"
    ```

## Authorize threads

Every invocation, stream, resume, and state read passes `thread_id` to the
`CheckpointConfig` authorizer before anything runs; a rejection raises
`ConfigurationError("checkpoint access is not authorized")`.

- Encode ownership in thread ids, for example `"<tenant>:<run id>"`.
- Check the thread against the authenticated principal of the current request,
  typically through a `ContextVar` set by your authentication layer, as above.
- Never derive the authorizer's answer from user input alone.

## Background execution

Long-running and approval-gated runs belong in a durable job queue. The
reference applications use [procrastinate](https://procrastinate.readthedocs.io/)
on PostgreSQL:

- **One job per run.** Lock the job on the run id so a run never executes
  twice at the same time, and derive the thread id from the run id.
- **Execute or continue.** If the thread has pending work, resume it;
  otherwise start it. Completed steps and executed consequential tools are
  never repeated.
- **Retries.** Retry transient failures and worker shutdowns, and requeue jobs
  whose worker stopped sending heartbeats; the requeued job continues from the
  checkpoint.
- **Pauses.** When a run pauses, record why and end the job. After the
  reviewer decides, or the operator reconciles the action, enqueue the run
  again.

```python
from agloom import ResumeRequest

from agloom import APPROVAL_INTERRUPT, RECONCILIATION_INTERRUPT, ExecutionPaused

PAUSED_STATUS = {
    APPROVAL_INTERRUPT: "awaiting_approval",
    RECONCILIATION_INTERRUPT: "awaiting_reconciliation",
}


async def execute_run(agent, run_id: str, task: str) -> str:
    config = {"configurable": {"thread_id": run_id}}
    snapshot = await agent.aget_state(config)
    try:
        if snapshot.next or snapshot.interrupts:
            answer = await agent.aresume(ResumeRequest(config=config))
        else:
            answer = await agent.ainvoke(task, config)
    except ExecutionPaused as paused:
        value = paused.interrupts[0].value
        kind = value.get("type") if isinstance(value, dict) else None
        status = PAUSED_STATUS.get(kind, "paused")
        await record_pause(run_id, status, paused.interrupts)  # your persistence
        return status
    await record_answer(run_id, answer.content)  # your persistence
    return "completed"
```

The [Project Engineering Studio](https://github.com/smuniharish/agloom/tree/master/examples/project_engineering_studio)
reference application implements this pattern end to end, including aborts,
stalled-job recovery, and approval-driven resumes.

## Handle failures of side effects

If a consequential tool raises, or a worker dies while it runs (detected when
the execution lease expires), the action's outcome is unknown and Agloom emits
`ActionFailed`. The tool is not run again for that key until an operator
checks the external system and reconciles the action. Checkpointed runs pause
with a `RECONCILIATION_INTERRUPT`; runs without a checkpointer raise
agentbarrier's `ActionOutcomeUnknown`.

```bash
agentbarrier approvals list --postgres-dsn-env DATABASE_URL --status unknown
agentbarrier approvals reconcile <action-id> --postgres-dsn-env DATABASE_URL \
  --outcome not_committed --resolved-by alice --reason "No refund in the payments console"
```

`not_committed` lets the next call run the action once more, after a fresh
approval when its rule requires one; use it only when the external system
shows no effect. Use
`--outcome committed` with `--result-json` when the external effect is proven;
the next call replays that result. Operators can also activate emergency
pauses and atomic action limits with `agentbarrier controls`, and verify audit
receipts with `agentbarrier audit`. See
[Failures and reconciliation](../concepts/policies.md#failures-and-reconciliation).

## Cancel runs

| Method | Scope | Behavior |
| --- | --- | --- |
| Cancel the `asyncio` task running `ainvoke` or `astream`, or close the stream | One run | The run stops and observers receive `ExecutionCancelled` |
| `agent.stop()` | Every active run of that agent instance | Cooperative: each run raises [`CancellationError`](../api/errors.md#agloom.CancellationError) at its next model call, tool call, or graph step, never in the middle of a tool |

Because `agent.stop()` affects all runs of the agent, use it for shutdown or
for an agent dedicated to one run. A cancelled checkpointed run can be
resumed later with `aresume`.

## Set limits

Size the bounds for your workload so no run consumes unbounded time or tools:

| Setting | Default | Bounds |
| --- | --- | --- |
| `LoopPolicy(max_iterations=...)` | `1` | Loop iterations |
| `LoopPolicy(max_duration=...)` | `300` s | Loop wall-clock time, checked between iterations |
| `LoopPolicy(max_tool_calls=...)` | `1000` | Tool calls per invocation |
| `ExecutionLimits(worker_timeout=...)` | none | One Supervisor, Swarm, or Blackboard worker |
| `ExecutionLimits(max_handoffs=..., max_plan_steps=..., max_workers=...)` | `8`, `8`, `4` | Delegations, Swarm transfers, plan size, and parallel branches |
| `ExecutionLimits(max_depth=..., max_children=..., max_execution_time=...)` | `0`, `16`, `120` s | Recursive child executions |

Also set timeouts and retries on your model client and tools, since a single
model or tool call is not interrupted mid-flight. See
[Limits and recursion](../concepts/limits.md).

## Add telemetry

Create one [`Telemetry`](../api/observability.md#agloom.Telemetry) per process
and pass its observer to every agent; shut it down when the process stops:

```python
from agloom import ObservabilityConfig, Telemetry, TelemetryConfig

telemetry = Telemetry(
    TelemetryConfig(
        service_name="support-agent",
        resource_attributes={"service.instance.id": "worker-1"},
        otlp_endpoint="http://otel-collector:4317",
    )
)
observability = ObservabilityConfig(observers=[telemetry.observer()])
# AgentConfig(..., observability=observability)
# on shutdown: agent.close(); telemetry.shutdown()
```

If the application already configures OpenTelemetry, use
`OpenTelemetryObserver()` instead. Add `LangfuseObserver` (`agloom[langfuse]`)
for traces and `LoggingObserver` for structured logs. Traces contain prompts
and tool arguments, so apply your data-retention rules; event payloads and
logs do not contain them. Alert on execution failures, failed consequential
actions, repeated denials, worker timeouts, pending approvals, and loops that
end on budgets or stagnation.

Backend setup (Collector, Prometheus, Grafana, Langfuse, and the Docker
Compose stack in `examples/observability/`) is covered in
[Observability backends](../integrations/observability.md).

## Run MCP servers safely

The application owns MCP connections. Open the runtime once in your server's
lifespan, register servers with discovery, pass the runtime to the agents, and
close it on shutdown:

```python
from contextlib import asynccontextmanager

from mcp_capability_router import MCPRuntime, RefreshPolicy, RegisterServerRequest

from agloom import AgentConfig, CapabilityConfig, create_agent


@asynccontextmanager
async def lifespan(app):
    async with MCPRuntime() as runtime:
        await runtime.register(
            RegisterServerRequest(
                server_id="inventory",
                target="https://mcp.example.com/inventory/mcp",
                refresh=RefreshPolicy(on_register=True, interval=300),
            )
        )
        app.state.agent = create_agent(
            AgentConfig(model=model, capabilities=CapabilityConfig(mcp=runtime), policy=policy)
        )
        yield
        app.state.agent.close()
```

Without `on_register=True` (or an explicit refresh), the agent sees no MCP
capabilities. Write policy rules against `<server_id>__<tool>` names, and
treat MCP servers and their outputs as untrusted. See
[MCP](../integrations/mcp.md).

## Keep secrets out

- Keep credentials in environment variables or a secret manager; never in
  prompts, tool arguments, code, or logs.
- The agentbarrier CLI reads database connection strings from a named
  environment variable (`--postgres-dsn-env`), so they never appear on the
  command line.
- Put trusted instructions only in `system_prompt`, topology configuration,
  and reviewed skills registered with `SkillsMiddleware`. Agloom rejects system
  and tool messages in input, so callers cannot inject instructions or forge
  tool results.
- Treat tool results, retrieved documents, and MCP outputs as untrusted. Keep
  consequential actions behind policy: injected text can ask for a refund, but
  it cannot approve one.

## Production checklist

- [x] PostgreSQL checkpointer and policy store, schemas migrated before
  workers start; `LANGGRAPH_STRICT_MSGPACK=true`.
- [x] An authorizer that checks thread ownership against the authenticated
  principal; thread ids that encode the tenant.
- [x] Separate `namespace` and `organization_id` per agent and tenant.
- [x] A policy for every agent with tools; every side-effecting tool declared
  `consequential` with a business idempotency key; approval TTLs.
- [x] Code execution and file access isolated in a sandbox at the tool level.
- [x] The async API in async servers; agents created once and closed on
  shutdown.
- [x] Loop budgets, execution limits, and client timeouts sized for the
  workload.
- [x] Telemetry with alerts, and an on-call procedure for approvals and
  reconciliation.

## Expected result

Workers can restart at any time without losing runs or repeating side
effects, every thread is authorized against its owner, and every decision is
visible in metrics, traces, and logs.

## Related

- [Memory and checkpoints](../concepts/memory.md)
- [Policies and approvals](../concepts/policies.md) and [Write policies](writing-policies.md)
- [Observability backends](../integrations/observability.md)
- [Security](../project/security.md)
