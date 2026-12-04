# Integrations

Agloom connects to ecosystem packages through `create_agent()` arguments. The
application creates and owns each component, and closes it when it shuts down.

## MCP servers

```python
from mcp_capability_router import MCPRuntime, RefreshPolicy, RegisterServerRequest

async with MCPRuntime() as runtime:
    await runtime.register(RegisterServerRequest(
        server_id="github",
        target="https://mcp.example.com/mcp",
        refresh=RefreshPolicy(on_register=True),   # required to discover capabilities
    ))
    agent = create_agent(model=model, mcp=runtime)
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
- `agent.aexecute_capability(name, input)` returns MCP results unchanged: a
  tool returns FastMCP's `CallToolResult`, a resource returns its contents, and
  a prompt returns MCP's `GetPromptResult`.
- Agents with `mcp=` are async only.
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
  `agent.resume(config, {"decisions": [{"type": "approve"}]})`, an `edit`
  decision with `edited_action`, or `reject`.
- **Other LangChain middleware** (PII redaction, model-call limits, to-do
  lists) works the same way. Tools that middleware provides are registered as
  capabilities and governed by the Policy Manager like any other tool.

## Ecosystem adapters

All exported from `agloom`, imported lazily, async only (a sync call raises
`ConfigurationError`). The application owns and closes each component.

| Adapter | Package | Pass as |
| --- | --- | --- |
| `SkillsMiddleware(skill_manager, top_k=3)` | agskillmanager (`import skill_manager`) | `middleware=` |
| `SufficiencyMiddleware(SufficiencyEngine(model_call=...))` | sufficiency-engine | `middleware=` |
| `ResourceAdmissionMiddleware(manager, model=..., tools=WorkloadRequirements(...))` | resourcera | `middleware=` |
| `ToolOutputParsingMiddleware({"tool_name": parser})` | parsefabric | `middleware=` |
| `context_middleware(model, trigger=..., keep=...)` | contextsage | `middleware=` |
| `behavior_middleware(BehaviorEngine(...), scope=...)` | behaviorweave | `middleware=` |
| `RetrievalLoomCapabilityRouter(RetrievalEngine(EngineSetup()), max_results=8)` | retrievalloom | `capability_router=` |
| `sandbox_tool(Sandbox(backend=...), policy=...)` | isolattice | `tools=` |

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
  only. feedback-manager 0.3 takes request objects:
  `submit(SubmitFeedbackRequest(...))`, `acknowledge(FeedbackIdRequest(...))`,
  `resolve(CloseFeedbackRequest(...))`.
- `refresh=RefreshEngine(RefreshEngineConfig(source=..., operation=...))` from
  refresh-engine 2.x, with `LoopPolicy(allow_refresh=True)`, reloads stale
  sources between iterations. The source subclasses `ResourceSource`. Async
  only.

## Structured output

```python
from pydantic import BaseModel

class Report(BaseModel):
    summary: str
    risks: list[str]

structured = agent.with_structured_output(Report)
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
- Every checkpointer needs `checkpoint_authorizer=lambda thread_id: ...`, which
  must confirm the caller owns the thread.

## Observability

```python
from agloom import LangfuseObserver, LoggingObserver, PrometheusObserver  # Langfuse: pip install "agloom[langfuse]"

prometheus = PrometheusObserver(namespace="agloom_support")
prometheus.start_http_server(9464, address="0.0.0.0")
agent = create_agent(model=model, observers=[
    LoggingObserver(),
    prometheus,
    LangfuseObserver(),   # reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL
])
```

- Plain callables are observers too: `observers=[lambda event: ...]`.
- `LangfuseObserver` needs the `langfuse` extra; without it, creating one
  raises `ConfigurationError`.
- `explainability=agxai.XAIRuntime(application_id="support")` records evidence, decisions, and
  explanations (opt-in, agxai 2.x). Call `agent.flush()` before exit.
- `agent.close()` flushes and shuts down the observers. Components the
  application passed in stay open.
