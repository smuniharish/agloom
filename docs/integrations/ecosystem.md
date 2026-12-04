# Ecosystem packages

Agloom builds on a family of focused packages. Every one is a core dependency,
and each plugs into an existing `create_agent` extension point. The
application creates and owns each component (engine, manager, sandbox), opens
it, and closes it when it shuts down. Agloom never closes it.

| Package | What it adds | How it plugs in |
| --- | --- | --- |
| [a2a-sdk](https://pypi.org/project/a2a-sdk/) | Agent-to-agent messages and task lifecycle | `create_a2a_handler`, `a2a_send_message_tool` ([A2A](../guide/concepts/a2a.md)) |
| [agxai](https://pypi.org/project/agxai/) | Evidence, decisions, and explanations | `ObservabilityConfig(explainability=...)` |
| [agentbarrier](https://pypi.org/project/agentbarrier/) | Tool-call policies and exactly-once actions | `policy=` ([Policies](../guide/concepts/policies.md)) |
| [mcp-capability-router](https://pypi.org/project/mcp-capability-router/) | MCP tools, resources, and prompts | `CapabilityConfig(mcp=...)` ([Capabilities](../guide/concepts/capabilities.md)) |
| [feedback-manager](https://pypi.org/project/feedback-manager/) | Human and evaluator feedback for loops | `feedback=` |
| [refresh-engine](https://pypi.org/project/refresh-engine/) | Reloading stale sources between iterations | `refresh=` |
| [contextsage](https://pypi.org/project/contextsage/) | Information-aware summarization | `context_middleware` |
| [behaviorweave](https://pypi.org/project/behaviorweave/) | Behavioral guardrails | `behavior_middleware` |
| [agskillmanager](https://pypi.org/project/agskillmanager/) | Per-request skill instructions | `SkillsMiddleware` |
| [sufficiency-engine](https://pypi.org/project/sufficiency-engine/) | Clarifying questions before work starts | `SufficiencyMiddleware` |
| [resourcera](https://pypi.org/project/resourcera/) | Admission control for model and tool calls | `ResourceAdmissionMiddleware` |
| [parsefabric](https://pypi.org/project/parsefabric/) | Structured events from tool output | `ToolOutputParsingMiddleware` |
| [retrievalloom](https://pypi.org/project/retrievalloom/) | Retrieval-ranked tool selection | `RetrievalLoomCapabilityRouter` |
| [isolattice](https://pypi.org/project/isolattice/) | Sandboxed command execution | `sandbox_tool` |

```mermaid
flowchart LR
    request([Request]) --> sufficiency[SufficiencyMiddleware<br/>sufficiency-engine]
    sufficiency -- missing information --> question([Clarifying question])
    sufficiency -- ready --> router[RetrievalLoomCapabilityRouter<br/>retrievalloom]
    router --> skills[SkillsMiddleware<br/>agskillmanager]
    skills --> context[context_middleware<br/>contextsage]
    context --> admission[ResourceAdmissionMiddleware<br/>resourcera]
    admission --> model[[Model call]]
    model --> behavior[behavior_middleware<br/>behaviorweave]
    behavior --> policy[PolicyManager<br/>agentbarrier]
    policy --> tool[[Tool call, e.g. sandbox_tool<br/>isolattice]]
    tool --> parsing[ToolOutputParsingMiddleware<br/>parsefabric]
    parsing --> model
```

The integrations are exported from `agloom` and import their package on first
use. The engines are asynchronous, so agents that use them run with
`ainvoke`, `astream`, or `ainvoke_loop`; a synchronous call raises
`ConfigurationError`. Middleware that only governs one side, for example
`ResourceAdmissionMiddleware(tools=...)`, lets synchronous calls on the other
side through.

## Agent-to-agent communication with A2A

Agloom's A2A adapter uses the official `a2a-sdk` message, task, artifact,
request-handler, and client types. The server adapter currently accepts text
parts and returns text output. Its default task store is in-memory; pass an
application-owned `TaskStore` when a different persistence strategy is needed.

Create a policy-bound handler and dispatch a local SDK request through the same
handler path:

```python
from a2a.server.context import ServerCallContext
from a2a.types import Message, Part, Role, SendMessageRequest

from agloom import create_a2a_handler, invoke_in_process

handler = create_a2a_handler(agent, policy, agent_card)
request = SendMessageRequest(
    message=Message(role=Role.ROLE_USER, parts=[Part(text="Investigate the alert")])
)
response = await invoke_in_process(handler, request, ServerCallContext())
```

For remote calls, the application creates and owns the official SDK client.
Adding the tool to `create_agent` routes remote messages through Agloom's normal
tool policy:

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
    answer = await agent.ainvoke("Ask the remote agent to inspect the alert")
```

`a2a_send_message_tool` supports text messages and returns an SDK `Message` or
aggregated `Task` as JSON. It bounds request/response sizes, event count, and
artifact count; it does not close the client. Use asynchronous agent methods.
Remote network interoperability, authentication, and push-notification flows
are not validated by these adapters.

The A2A SDK emits a deprecation warning for its legacy tracing when OpenTelemetry
is installed. Configure its newer `OpenTelemetryPlugin`, or set
`OTEL_INSTRUMENTATION_A2A_SDK_ENABLED=false` when legacy SDK tracing is not
desired; Agloom does not change this process-wide SDK setting.

## Skills with agskillmanager

`SkillsMiddleware` discovers the skills that match the latest user message
and appends their instructions to the system prompt of every model call.
Results are cached per message.

```python
from skill_manager import SkillManager

from agloom import AgentConfig, SkillsMiddleware, create_agent

async with SkillManager() as skills:
    agent = create_agent(
        AgentConfig(
            model=model, tools=tools, middleware=[SkillsMiddleware(skills, top_k=3)]
        )
    )
    answer = await agent.ainvoke("Write release notes for 2.1")
```

## Clarifying questions with sufficiency-engine

`SufficiencyMiddleware` assesses whether the request contains what the task
needs before the agent starts. When required information is missing, the run
ends immediately and answers with the clarifying questions; no model or tool
call is made.

```python
from sufficiency_engine import SufficiencyEngine

from agloom import AgentConfig, SufficiencyMiddleware, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        middleware=[SufficiencyMiddleware(SufficiencyEngine(model_call=assess))],
    )
)
answer = await agent.ainvoke("Deploy the billing service.")
# "I need more information before I can do this:\n- Which platform ...?"
```

## Admission control with resourcera

`ResourceAdmissionMiddleware` holds a resourcera admission around each model
call, each tool call, or both, so
concurrent agents share machine capacity safely. A rejected model call raises
`ExecutionError`; a rejected tool call is answered with an error tool message
the model can act on.

```python
from resourcera import ResourceManager, WorkloadRequirements

from agloom import AgentConfig, ResourceAdmissionMiddleware, create_agent

async with ResourceManager() as resources:
    agent = create_agent(
        AgentConfig(
            model=model,
            tools=tools,
            middleware=[
                ResourceAdmissionMiddleware(
                    resources,
                    tools=WorkloadRequirements(memory="512MiB"),
                    wait_timeout=30,
                )
            ],
        )
    )
```

## Parsing tool output with parsefabric

`ToolOutputParsingMiddleware` parses the output of the tools you name. The
parse result becomes the tool message's
`artifact`, and the model sees a one-line event summary after the raw output,
for example `[Parsed 4 events: error x2, timeout x1, info x1]`.

```python
from parsefabric.builtins import ApplicationLogParser

from agloom import AgentConfig, ToolOutputParsingMiddleware, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        tools=[read_log],
        middleware=[ToolOutputParsingMiddleware({"read_log": ApplicationLogParser()})],
    )
)
```

## Tool selection with retrievalloom

`RetrievalLoomCapabilityRouter` ranks the capability catalog against the
request with a retrievalloom engine. The
catalog is indexed once per distinct catalog; when nothing matches, every
allowed capability is offered, up to `max_results`.

```python
from retrievalloom import EngineSetup, RetrievalEngine

from agloom import (
    AgentConfig,
    CapabilityConfig,
    RetrievalLoomCapabilityRouter,
    create_agent,
)

async with RetrievalEngine(EngineSetup()) as retrieval:
    agent = create_agent(
        AgentConfig(
            model=model,
            tools=many_tools,
            capabilities=CapabilityConfig(
                router=RetrievalLoomCapabilityRouter(retrieval, max_results=8)
            ),
        )
    )
```

## Sandboxed commands with isolattice

`sandbox_tool` gives the model a tool that runs a command in a fresh isolattice
sandbox per call and returns its exit code,
output, and duration as JSON. Output is capped at `max_output_chars`; timeouts
and sandbox failures are returned to the model as tool errors. Govern it with
the Policy Manager like any other tool.

```python
from isolattice import Sandbox

from agloom import AgentConfig, create_agent, sandbox_tool

agent = create_agent(
    AgentConfig(
        model=model,
        tools=[sandbox_tool(Sandbox(backend=backend), policy=sandbox_policy)],
    )
)
```

## Context and behavior

`context_middleware` builds ContextSage's `IntelligentSummarizationMiddleware`
from a model and token budgets, and `behavior_middleware` builds a
`BehaviorWeaveMiddleware` that feeds decisions into
[Loop Engineering](../guide/concepts/loop-engineering.md) through
`behavior_signals`. Both are shortcuts for the configuration described in
[LangChain middleware](middleware.md).

```python
from behaviorweave import BehaviorEngine

from agloom import AgentConfig, behavior_middleware, context_middleware, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        middleware=[
            context_middleware(
                model, trigger=("tokens", 60_000), keep=("messages", 20)
            ),
            behavior_middleware(BehaviorEngine(policies=rules), scope="session-42"),
        ],
    )
)
```
