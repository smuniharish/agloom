# Dependency capabilities

Agloom orchestrates capabilities that its dependencies already provide. It
owns execution decisions, topology coordination, Loop Engineering, policy
application and agent lifecycle; everything else comes from the packages
below. Versions are the ones locked in `uv.lock` and tested in CI.

```mermaid
flowchart TB
    A["Agloom<br/>execution selection, topologies,<br/>Loop Engineering, governance, lifecycle"]
    A --> RT["Runtime<br/>LangChain, LangGraph"]
    A --> GOV["Governance<br/>agentbarrier, jsonschema"]
    A --> INT["Interoperability<br/>mcp-capability-router, a2a-sdk"]
    A --> OBS["Observability<br/>OpenTelemetry, structlog, Langfuse"]
    A --> ECO["Ecosystem packages<br/>agxai, xstructured, refresh-engine, ..."]
```

## Core dependencies

| Package | Locked | Responsibility | Public APIs Agloom uses |
|---|---|---|---|
| `langchain` | 1.5.2 | Agent loop and middleware | `langchain.agents.create_agent`, `AgentMiddleware`, `ModelRequest`, `ToolCallRequest`, `hook_config` |
| `langchain-core` | 1.9.0 | Models, messages, tools, retrievers, callbacks | `BaseChatModel`, message classes, `BaseTool`, `BaseRetriever`, `BaseCallbackHandler` |
| `langgraph` | 1.2.25 | Graph execution, checkpoints, interrupts, streaming | `StateGraph`, `Send`, `Command`, `interrupt`, `BaseCheckpointSaver`, `get_stream_writer`, `entrypoint`, `task` |
| `pydantic` | 2.14.4 | Configuration and model validation | `BaseModel`, `ConfigDict`, `Field`, validators, `SecretStr` |
| `agentbarrier` | 1.1.0 | Runtime policy, approvals, action limits, idempotent consequential actions | `RuntimeBarrier`, `RuntimePolicy`, `PolicyRule`, `RuntimeAction`, its errors |
| `jsonschema` | 4.26.0 | Tool argument validation | `validators.validator_for` |
| `mcp-capability-router` (`langchain` extra) | 3.0.0 | MCP servers, capability discovery and execution | `MCPRuntime`, request types, `to_langchain_tool` |
| `a2a-sdk` (`http-server` extra) | 1.4.0 | A2A server, client, task store, agent card | `AgentExecutor`, `DefaultRequestHandler`, `Client`, `AgentCard`, task and push stores |
| `protobuf` | 7.36.2 | A2A message payload conversion | `json_format`, `Timestamp` |
| `opentelemetry-api`, `-sdk`, `-exporter-otlp-proto-grpc` | 1.46.0 (floor 1.45.3) | Traces and metrics | Tracer and meter providers, `BatchSpanProcessor`, `PeriodicExportingMetricReader`, OTLP exporters, samplers |
| `structlog` | 26.1.0 | Structured logging observer | `structlog` loggers |
| `agxai` (`langgraph` extra) | 2.0.1 | Explainability of decisions | `XAIRuntime` |
| `xstructured` | 1.0.1 | Structured output from any chat model | `with_xstructured_output` |
| `refresh-engine` | 2.0.0 | Evidence refresh in Loop Engineering | `RefreshEngine`, `RefreshRequest` |
| `feedback-manager` (`langchain` extra) | 0.3.1 | Feedback capture for loop runs | `FeedbackManager` and request types |
| `sufficiency-engine` | 2.0.0 | Answer sufficiency assessment | `SufficiencyEngine`, `AssessmentRequest` |
| `agskillmanager` | 3.0.0 | Skill discovery and loading | `skill_manager.api.SkillManager` |
| `contextsage` (`langchain` extra) | 2.0.0 | Context summarization | `IntelligentSummarizationMiddleware` and its configs |
| `behaviorweave` | 1.3.0 | Behavioral guardrails | `BehaviorWeaveMiddleware`, `BehaviorEngine` |
| `parsefabric` | 2.0.0 | Tool output parsing | `ParseEngine`, `ParseRequest` |
| `resourcera` | 0.5.0 | Resource admission | `ResourceManager`, `AdmissionRequest` |
| `retrievalloom` | 1.0.0 | Retrieval-based capability routing | `RetrievalEngine`, `RetrievalRequest` |
| `isolattice` | 0.3.1 | Sandboxed code execution | `Sandbox`, `SandboxPolicy`, `ExecutionRequest` |

## Optional extras

| Extra | Packages | Why optional |
|---|---|---|
| `langfuse` | `langfuse` 5.3.0, `agxai[langfuse]` | A specific tracing backend; OpenTelemetry is the default |
| `postgres` | `langgraph-checkpoint-postgres` 3.2.1, `agentbarrier[postgres-binary]` | Durable checkpoints and policy state on PostgreSQL |
| `sqlite` | `langgraph-checkpoint-sqlite` 3.1.3 | Local durable checkpoints |

OpenTelemetry is a core dependency, not an extra, because Agloom's
observability is built on it. Backend-specific integrations stay optional.

## What Agloom adds and why

| Area | Agloom code | Why it is not in a dependency |
|---|---|---|
| Execution selection and topologies | `analysis/`, `topology/`, `compiler/` | Choosing and composing ReAct, Supervisor, Pipeline, Planner, Reflection, Swarm, Blackboard and Hybrid execution is Agloom's product. The graphs are built from LangGraph primitives. |
| Loop Engineering | `loop/` | Continuation, assessment, budgets and termination across runs. Refresh, feedback and sufficiency are delegated to their packages. |
| Policy application | `policy/` | A LangChain middleware that applies agentbarrier decisions to tool calls, plus argument validation with `jsonschema`. agentbarrier evaluates the policy. |
| Capability routing | `capabilities/` | Selects which tools a run sees. MCP execution stays in `mcp-capability-router`. |
| A2A adapter | `a2a.py` | Binds an Agloom agent to the SDK's `AgentExecutor` with caller isolation and policy. The protocol, transport and types are the SDK's. |
| Observers | `observability/` | Translates Agloom's lifecycle events into OpenTelemetry spans and metrics and structlog records. No tracing engine of its own. |
| Ecosystem middleware | `integrations/` | Thin adapters that plug each package into `create_agent`; each imports its package on first use. |

## UI protocols

A2UI, OpenUI and AG-UI are not Agloom dependencies. The reference
applications use the official SDKs directly (`a2ui-core` and `@a2ui/react`;
`@openuidev/react-lang` and `@openuidev/react-ui`; `ag-ui-protocol` and
`@ag-ui/client`) and keep their adapters in the application. `ag-ui-langgraph`
was evaluated and not used: it wraps a compiled LangGraph `StateGraph` and
reads its nodes and state, so it cannot wrap an Agloom `Agent`. OpenUI's
`agUIAdapter` was also not used: at 0.20.3 it depends on the pre-1.0
`@ag-ui/core` 0.0.x line, while the applications use AG-UI 1.x. See
[`examples/DEPENDENCY_AUDIT.md`](https://github.com/smuniharish/agloom/blob/master/examples/DEPENDENCY_AUDIT.md)
for the applications' dependencies.

## Removed overlap

- `prometheus-client`: replaced by OpenTelemetry metrics exported through a
  Collector.
- NumPy: no longer imported directly.
- `typing_extensions`: no longer imported; Agloom uses `typing.TypedDict`
  on Python 3.12 and newer.
- The `postgres-binary` extra: folded into `postgres`.
