# Integrations

Agloom connects to ecosystem packages through `AgentConfig` fields. The
application creates and owns each component, and closes it when it shuts down.

## MCP servers

```python
from mcp_capability_router import MCPRuntime, RefreshPolicy, RegisterServerRequest

from agloom import AgentConfig, CapabilityConfig, create_agent

async with MCPRuntime() as runtime:
    await runtime.register(
        RegisterServerRequest(
            server_id="github",
            target="https://mcp.example.com/mcp",
            # required to discover capabilities
            refresh=RefreshPolicy(on_register=True),
        )
    )
    agent = create_agent(
        AgentConfig(model=model, capabilities=CapabilityConfig(mcp=runtime))
    )
    answer = await agent.ainvoke("Summarize the open issues")
```

mcp-capability-router 3.x takes one request object per call
(`RegisterServerRequest`, `ExecuteRequest`, `CapabilityRequest`,
`PromptRequest`). Agloom builds the execute, resource, and prompt requests
itself.

- Targets can be a URL, a script path, an MCP configuration mapping, an
  in-process `fastmcp.FastMCP` server, a transport, or a `fastmcp.Client`.
- MCP tools become tools named `<server_id>__<tool>`. Resources and prompts
  are capabilities named `mcp:<capability_id>`.
- `agent.aexecute_capability(CapabilityExecutionRequest(name=name, input=input))` returns MCP results unchanged: a
  tool returns FastMCP's `CallToolResult`, a resource returns its contents, and
  a prompt returns MCP's `GetPromptResult`.
- Agents with `CapabilityConfig(mcp=...)` are async only.
- For stdio servers, set `"keep_alive": false` in the server configuration so
  closing the runtime also stops the server process.

## LangChain middleware

`middleware=[...]` takes any LangChain `AgentMiddleware`. It wraps every
tool-capable agent that Agloom builds, inside capability routing and outside
the Policy Manager.

- **Context management:** ContextSage 2.x summarizes long histories. It is a
  core dependency, installed with `contextsage[langchain]`:

  ```python
  from contextsage import BudgetConfig, ContextSageConfig, ModelBudget, ReductionConfig
  from contextsage.integrations.langchain import (
      IntelligentSummarizationMiddleware, LangChainMiddlewareConfig,
      LangChainSummaryModel, LangChainTokenCounter,
  )

  counter = LangChainTokenCounter()
  summarizer = IntelligentSummarizationMiddleware(LangChainMiddlewareConfig(
      context=ContextSageConfig(
          model=LangChainSummaryModel(model),
          budget=BudgetConfig(target=ModelBudget(128_000), summary=ModelBudget(64_000),
                              target_counter=counter, summary_counter=counter),
          reduction=ReductionConfig(trigger=("messages", 40), keep=("messages", 20)),
      )
  ))
  ```
- **Behavioral guardrails:** BehaviorWeave with Loop Engineering signals:

  ```python
  from behaviorweave import BehaviorEngine
  from behaviorweave.integrations.langchain import BehaviorWeaveMiddleware
  from agloom import behavior_signals

  guard = BehaviorWeaveMiddleware(BehaviorEngine(policies=[...]),
                                  on_decision=behavior_signals)
  ```

  The scope defaults to the LangGraph `thread_id`; pass `scope=` when running
  without a thread.
- **Tool review:** `langchain.agents.middleware.HumanInTheLoopMiddleware(interrupt_on={"restock": True})`
  pauses before the tool runs (needs a checkpointer). Resume with
  `agent.resume(ResumeRequest(config=config, value={"decisions": [{"type": "approve"}]}))`, an `edit`
  decision with `edited_action`, or `reject`.
- **Other LangChain middleware** (PII redaction, model-call limits, to-do
  lists) works the same way. Tools that middleware provides are registered as
  capabilities and governed by the Policy Manager like any other tool.

## Ecosystem adapters

All exported from `agloom`, imported lazily, async only (a sync call raises
`ConfigurationError`). The application owns and closes each component.

| Adapter | Package | Pass as |
| --- | --- | --- |
| `SkillsMiddleware(SkillsMiddlewareConfig(manager=skill_manager, top_k=3))` | agskillmanager (`import skill_manager`) | `middleware=` |
| `SufficiencyMiddleware(SufficiencyMiddlewareConfig(engine=engine))` | sufficiency-engine | `middleware=` |
| `ResourceAdmissionMiddleware(ResourceAdmissionConfig(manager=manager, tools=requirements))` | resourcera | `middleware=` |
| `ToolOutputParsingMiddleware(ToolOutputParsingConfig(parsers={"tool_name": parser}))` | parsefabric | `middleware=` |
| `context_middleware(ContextMiddlewareConfig(model=model, trigger=..., keep=...))` | contextsage | `middleware=` |
| `behavior_middleware(BehaviorMiddlewareConfig(engine=engine, scope=...))` | behaviorweave | `middleware=` |
| `RetrievalLoomCapabilityRouter(RetrievalLoomRouterConfig(engine=engine, max_results=8))` | retrievalloom | `CapabilityConfig(router=...)` |
| `sandbox_tool(SandboxToolConfig(sandbox=sandbox, policy=...))` | isolattice | `tools=` |

Import the configs from `agloom.integrations`.

- `SkillsMiddleware` appends registered skill instructions to the system
  message; the user's message only selects them. Register only reviewed skills,
  never end-user, external, or tool-produced content.
- `SufficiencyMiddleware` ends the run with clarifying questions when the
  request lacks required information; no model call is made.
- `ResourceAdmissionMiddleware`: a rejected model call raises `ExecutionError`;
  a rejected tool call returns an error tool message. Pass at least one of
  `model=` or `tools=`.
- `ToolOutputParsingMiddleware` stores the `ParseResult` as the tool message
  `artifact` and appends an event summary for the model.
- `sandbox_tool` returns JSON (`exit_code`, `stdout`, `stderr`, `truncated`,
  `duration`); timeouts become tool errors.

## Feedback and refresh

- `feedback=feedback_manager.FeedbackManager(...)` supplies human feedback to
  loops (notes targeted at the thread) and records evaluator feedback. Async
  only. feedback-manager 0.4 takes request objects:
  `submit(SubmitFeedbackRequest(...))`, `acknowledge(FeedbackIdRequest(...))`,
  `resolve(CloseFeedbackRequest(...))`.
- `refresh=RefreshEngine(RefreshEngineConfig(source=..., operation=...))` from
  refresh-engine 3.x, with `LoopPolicy(allow_refresh=True)`, reloads stale
  sources between iterations. The source subclasses `ResourceSource`, and
  the async operation takes one `RefreshOperationContext`. Async only.

## Structured output

```python
from xstructured import ParserRequest

from agloom import StructuredOutputConfig

from pydantic import BaseModel

class Report(BaseModel):
    summary: str
    risks: list[str]

structured = agent.with_structured_output(StructuredOutputConfig(parser=ParserRequest(target=Report)))
report = (await structured.ainvoke("Assess the release")).structured
```

xstructured validates the answer, recovers conservatively from formatting
slips, and asks a model to repair a failing answer when you pass `repair=`.
Pass `inject_instructions=False` to place `structured.instructions` in your own
prompt.

## Persistence

- Checkpointers come from LangGraph: `InMemorySaver`, `SqliteSaver`
  (`agloom[sqlite]`), and `PostgresSaver` or `AsyncPostgresSaver`
  (`agloom[postgres]`, which includes psycopg's bundled libpq).
- Pass the checkpointer as `CheckpointConfig(checkpointer=..., authorizer=lambda
  thread_id: ...)`; the authorizer is required and must confirm the caller owns
  the thread.

## Observability

```python
import os

# LangfuseObserver needs: pip install "agloom[langfuse]"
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
    )
)
agent = create_agent(
    AgentConfig(
        model=model,
        observability=ObservabilityConfig(
            observers=[
                LoggingObserver(),
                telemetry.observer(),  # OpenTelemetry spans and metrics over OTLP
                # reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL
                LangfuseObserver(),
            ]
        ),
    )
)
try:
    answer = agent.invoke("Where is order A-1001?")
finally:
    agent.close()
    telemetry.shutdown()  # the application owns the providers
```

- OpenTelemetry is the only metrics and tracing instrumentation; its API, SDK,
  and OTLP exporter are core dependencies. Prometheus scrapes the metrics from
  an OpenTelemetry Collector that receives OTLP. With providers the host
  already configured, pass `OpenTelemetryObserver()` instead.
- Plain callables are observers too: `ObservabilityConfig(observers=[lambda event: ...])`.
- `LangfuseObserver` needs the `langfuse` extra; without it, creating one
  raises `ConfigurationError`.
- Pass `agxai.XAIRuntime(agxai.XAIConfig(application_id="support"))` as
  `ObservabilityConfig(explainability=...)` to record evidence, decisions, and
  explanations (opt-in, agxai 2.0.2 or later). Call `agent.flush()` before exit.
- `agent.close()` flushes and shuts down the observers. Components the
  application passed in stay open.
