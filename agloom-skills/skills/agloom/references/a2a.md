# A2A and OpenTelemetry

## Serve an agent over A2A

Agloom adapts agents to the official `a2a-sdk` (A2A 1.0). Build a card and the
SDK request handler, then mount the SDK routes behind authentication:

```python
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.types import AgentSkill
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware

from agloom import (
    A2AAgentCardConfig,
    A2AHandlerConfig,
    create_a2a_agent_card,
    create_a2a_handler,
)

card = create_a2a_agent_card(
    A2AAgentCardConfig(
        name="Reviewer",
        description="Reviews reports.",
        url="https://agents.example.com/reviewer",
        version="1.0.0",
        skills=(
            AgentSkill(
                id="review", name="Review", description="Reviews a report", tags=["review"]
            ),
        ),
    )
)
handler = create_a2a_handler(
    A2AHandlerConfig(
        agent=agent, policy=policy, agent_card=card, authorize=may_use_reviewer
    )
)
app = Starlette(
    routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(handler, rpc_url="/")],
    middleware=[Middleware(AuthenticationMiddleware, backend=token_backend)],
)
```

- `policy` must be the same `PolicyManager` passed to `create_agent`.
- Unauthenticated callers are rejected. `authorize(context) -> bool` (sync or
  async) runs for authenticated callers; only `True` allows the call.
  `allow_anonymous=True` disables the check for trusted private deployments.
- Each conversation runs on a thread derived from tenant, user name, and the
  A2A `context_id`. The default task store scopes tasks to tenant and user
  name. On multi-tenant hosts, set the verified tenant and a stable user
  identifier in the SDK call context. Application-owned task stores must
  enforce the same isolation.
- `push_notifications=True` on the card needs both `push_config_store=` and
  `push_sender=`; otherwise `ConfigurationError`.
- The executor accepts and returns text parts only.
- For in-process calls use `await invoke_in_process(A2AInvocationRequest(
  request_handler=handler, request=request,
  context=ServerCallContext(user=A2AUser("service-name"))))`.
- Use the typed inputs in new code. Separate arguments are deprecated;
  SDK dispatch and executor callback signatures are unchanged.

## Call a remote agent

```python
from a2a.client import ClientCallContext, ClientConfig, create_client

from agloom import (
    A2ASendMessageToolConfig,
    AgentConfig,
    a2a_send_message_tool,
    create_agent,
)

async with await create_client(
    url, client_config=ClientConfig(httpx_client=authed_client)
) as client:
    agent = create_agent(
        AgentConfig(
            model=model,
            tools=[
                a2a_send_message_tool(
                    A2ASendMessageToolConfig(
                        client=client, client_context=ClientCallContext(timeout=30)
                    )
                )
            ],
            policy=policy,
        )
    )
    answer = await agent.ainvoke("Ask the reviewer to check this report")
```

The tool is a governed Agloom action: give it an ALLOW rule (default deny).
It is async only; sync invocation raises `ConfigurationError`.

## OpenTelemetry

```python
from agloom import AgentConfig, ObservabilityConfig, OpenTelemetryObserver, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        observability=ObservabilityConfig(observers=[OpenTelemetryObserver()]),
    )
)
```

- Uses the host's global tracer and meter providers (or `tracer=`,
  `tracer_provider=`, `meter=`, `meter_provider=`; not both of a pair). Never
  configures or shuts them down.
- One `agloom.execution` span per run (ERROR status on failure) with
  payload-free `agloom.event` children; it nests under the current span.
- Metrics: `agloom.events`, `agloom.executions`, `agloom.execution.duration`,
  `agloom.executions.active`, `agloom.policy.actions`,
  `agloom.loop.iterations`, `agloom.workers`, `agloom.worker.duration`.
- To join A2A client and server traces, register the SDK's
  `a2a.plugins.otel.OpenTelemetryPlugin` on both sides; the Agloom execution
  span then becomes a child of the A2A server span.
- No spans around individual model or tool calls; use `LangfuseObserver` or
  LangChain tracing for that.
