# A2A

Agloom uses the official [A2A SDK](https://pypi.org/project/a2a-sdk/)
(`a2a-sdk`, a core dependency) to serve agents to other agents and to call
remote agents; [MCP](mcp.md) remains the protocol for agent-to-tool
communication. The adapter supports text messages and the SDK's task and
artifact lifecycle; it does not define a separate protocol. This page covers
serving an agent, authentication, in-process dispatch, calling remote agents,
and tracing.

```mermaid
sequenceDiagram
    participant C as A2A client
    participant M as Auth middleware
    participant H as SDK request handler
    participant E as AgloomAgentExecutor
    participant A as Agloom agent
    C->>M: JSON-RPC (Bearer token, traceparent)
    M->>H: request.user = verified caller
    H->>E: RequestContext (user, tenant)
    E->>E: authenticated? authorize(context)?
    E->>A: ainvoke(thread = hash(tenant, user, context_id))
    A-->>E: answer (policy-governed tools)
    E-->>H: Task + artifact events
    H-->>C: Task / stream
```

## Serving an Agloom agent

Describe the agent with an SDK `AgentCard` and create the SDK request handler:

```python
from a2a.types import AgentSkill

from agloom import create_a2a_agent_card, create_a2a_handler

card = create_a2a_agent_card(
    name="Reviewer",
    description="Reviews reports.",
    url="https://agents.example.com/reviewer",
    version="1.0.0",
    skills=[
        AgentSkill(id="review", name="Review", description="Reviews a report", tags=["review"])
    ],
)
handler = create_a2a_handler(agent, policy, card)
```

The supplied policy must be the same `PolicyManager` configured on the agent.
The card advertises the A2A 1.0 JSON-RPC binding and `text/plain` modes, which
is what the executor accepts and returns. The default task store is in-memory;
pass an application-owned A2A `TaskStore` when tasks must survive a restart.

Mount the handler with the SDK's Starlette routes behind your authentication
middleware:

```python
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware

app = Starlette(
    routes=[
        *create_agent_card_routes(card),
        *create_jsonrpc_routes(handler, rpc_url="/"),
    ],
    middleware=[Middleware(AuthenticationMiddleware, backend=my_token_backend)],
)
```

### Authentication and authorization

The executor fails closed: a request whose caller is not authenticated is
rejected before the agent runs. The SDK maps the Starlette `request.user` set by
your authentication backend to the call context. Pass `authorize=` to decide
which authenticated callers may use the agent; it receives the SDK
`ServerCallContext` and may be synchronous or asynchronous. Only a result that
is exactly `True` allows the call. `allow_anonymous=True` disables the
authentication check for trusted, private deployments.

Each A2A conversation runs on its own Agloom thread derived from the tenant,
the caller's user name, and the A2A `context_id`, so two callers that reuse the
same `context_id` never share checkpoints. The SDK task store is also scoped
to the caller: another user's task is reported as not found.

Conversation history needs a checkpointer on the agent
(`CheckpointConfig(checkpointer=..., authorizer=...)`); with a durable one,
history also survives a restart. An agent without a checkpointer answers every
message on its own (`Agent.persistent` is `False`). Pass
`require_history=True` to `create_a2a_handler` or `AgloomAgentExecutor` to
refuse that setup with a `ConfigurationError`.

### Content modes

The executor reads text parts and answers with text, so agent skills may
declare only `text/plain` input and output modes. `create_a2a_agent_card`
raises `ConfigurationError` for any other mode, such as images or files,
instead of advertising content the agent would never receive.

### Push notifications

To advertise push notifications, build the card with
`push_notifications=True` and pass both `push_config_store=` and
`push_sender=` (SDK implementations) to `create_a2a_handler`. Advertising them
without both raises `ConfigurationError`.

## In-process dispatch

For in-process calls, dispatch SDK requests through the official request
handler with an authenticated `A2AUser`:

```python
from a2a.server.context import ServerCallContext
from a2a.types import Message, Part, Role, SendMessageRequest

from agloom import A2AUser, invoke_in_process

request = SendMessageRequest(
    message=Message(role=Role.ROLE_USER, parts=[Part(text="Review this report")])
)
context = ServerCallContext(user=A2AUser("reports-service"))
response = await invoke_in_process(handler, request, context)
```

This uses the SDK's request, task, and message semantics without a network
transport.

## Calling a remote agent

Create the client with the official SDK and keep ownership of its lifecycle in
the application:

```python
from a2a.client import ClientCallContext, create_client

from agloom import AgentConfig, a2a_send_message_tool, create_agent

async with await create_client(agent_card_or_url) as client:
    agent = create_agent(
        AgentConfig(
            model=model,
            tools=[
                a2a_send_message_tool(
                    client,
                    client_context=ClientCallContext(timeout=30),
                )
            ],
            policy=policy,
        )
    )
    answer = await agent.ainvoke("Ask the remote agent to review this report")
```

The remote call is a normal Agloom tool action, so `PolicyManager` evaluates
and audits it. The adapter sends one text `Message` and returns an SDK
`Message` or aggregated `Task` as JSON. It bounds message size, stream events,
artifacts, and serialized output. Use `ainvoke` or another asynchronous
execution method; synchronous invocation of the remote tool raises
`ConfigurationError`. Supply credentials through the `httpx` client you pass
in `ClientConfig`.

Agloom's tests cover the round trip over HTTP, streaming and non-streaming,
with the SDK client, Starlette authentication, and the SDK JSON-RPC routes.
Interoperability with other A2A implementations is not validated.

## A2A tracing

Register the SDK's `a2a.plugins.otel.OpenTelemetryPlugin` on both sides to
propagate W3C trace context; on the server, pass it through
`create_a2a_handler(..., plugins=...)`. With an
[`OpenTelemetryObserver`](../api/observability.md#agloom.OpenTelemetryObserver)
on the serving agent, the `agloom.execution` span becomes a child of the A2A
server span, so a single trace covers the client call, the remote agent, and
its events. See [OpenTelemetry and Langfuse](observability.md#spans).

The A2A SDK 1.4.x legacy tracing emits a deprecation warning when OpenTelemetry
is installed. Set `OTEL_INSTRUMENTATION_A2A_SDK_ENABLED=false` when legacy SDK
tracing is not desired. Agloom does not change this process-wide setting.