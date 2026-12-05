# Examples

The repository ships 46 runnable example scripts and eleven reference
applications. Every script runs against a live model and asserts facts about
the result, so each one doubles as an end-to-end check of the feature it shows.

## Run the scripts

```bash
git clone https://github.com/smuniharish/agloom.git
cd agloom
uv sync
cp .env.example .env   # then set EXPLABS_API_KEY, EXPLABS_BASE_URL, EXPLABS_MODEL
uv run python examples/01_direct.py
```

`uv sync` installs the default dependency groups, which include everything the
scripts need (`langchain-openai`, `python-dotenv`, and the `postgres` and
`sqlite` extras). The scripts read an OpenAI-compatible endpoint that supports
tool calling and structured output from the `EXPLABS_*` variables in `.env`;
variables already set in the environment take precedence, and `.env` is
git-ignored.

| Variable | Needed by |
|---|---|
| `EXPLABS_API_KEY`, `EXPLABS_BASE_URL`, `EXPLABS_MODEL` | Every script |
| `AGLOOM_POSTGRES_URL` | `44_policy_postgres.py` and `47_postgres_checkpointer.py`; a PostgreSQL URL such as `postgresql://agloom@localhost:5432/agloom` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Optional for `23_observability.py`: exports spans and metrics over OTLP |
| `LANGFUSE_BASE_URL`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | Optional for `23_observability.py`: traces to a reachable Langfuse server |

To run every script as a test, use
`uv run pytest tests/test_examples.py -m network`.

## Execution

| Example | What it shows |
|---|---|
| [01_direct.py](https://github.com/smuniharish/agloom/blob/master/examples/01_direct.py) | A simple request runs DIRECT: one answer call, no graph, no tools |
| [02_automatic.py](https://github.com/smuniharish/agloom/blob/master/examples/02_automatic.py) | Automatic selection picks the right execution for each request |
| [03_planner.py](https://github.com/smuniharish/agloom/blob/master/examples/03_planner.py) | Planner: independent steps run in parallel waves, then one synthesis |
| [04_react_tools.py](https://github.com/smuniharish/agloom/blob/master/examples/04_react_tools.py) | ReAct: reasoning interleaved with tool calls |
| [05_supervisor.py](https://github.com/smuniharish/agloom/blob/master/examples/05_supervisor.py) | Supervisor: a coordinator delegates to specialist workers |
| [06_pipeline.py](https://github.com/smuniharish/agloom/blob/master/examples/06_pipeline.py) | Pipeline: fixed, ordered stages that build on each other |
| [07_reflection.py](https://github.com/smuniharish/agloom/blob/master/examples/07_reflection.py) | Reflection: draft, review, and revise until approved |
| [08_swarm.py](https://github.com/smuniharish/agloom/blob/master/examples/08_swarm.py) | Swarm: peers hand control to each other |
| [09_blackboard.py](https://github.com/smuniharish/agloom/blob/master/examples/09_blackboard.py) | Blackboard: specialists contribute to a shared board in parallel |
| [10_hybrid.py](https://github.com/smuniharish/agloom/blob/master/examples/10_hybrid.py) | Hybrid: two to four topologies in sequence |
| [11_recursion.py](https://github.com/smuniharish/agloom/blob/master/examples/11_recursion.py) | Planner steps as bounded recursive child executions |
| [12_no_recursion.py](https://github.com/smuniharish/agloom/blob/master/examples/12_no_recursion.py) | The default: Planner steps as plain step agents |

## Integrations and runtime

| Example | What it shows |
|---|---|
| [13_mcp.py](https://github.com/smuniharish/agloom/blob/master/examples/13_mcp.py) | MCP tools, resources, and prompts through an application-owned runtime |
| [14_context.py](https://github.com/smuniharish/agloom/blob/master/examples/14_context.py) | ContextSage middleware summarizes long histories without losing facts |
| [15_feedback.py](https://github.com/smuniharish/agloom/blob/master/examples/15_feedback.py) | Human feedback on a thread reaches the agent's next run |
| [16_behavior.py](https://github.com/smuniharish/agloom/blob/master/examples/16_behavior.py) | BehaviorWeave middleware stops runaway tool use, and the loop obeys |
| [17_refresh.py](https://github.com/smuniharish/agloom/blob/master/examples/17_refresh.py) | refresh-engine re-indexes changed sources when the loop needs it |
| [18_explainability.py](https://github.com/smuniharish/agloom/blob/master/examples/18_explainability.py) | Opt-in explainability with agxai |
| [19_structured_output.py](https://github.com/smuniharish/agloom/blob/master/examples/19_structured_output.py) | Validated Pydantic objects from any agent |
| [20_hitl.py](https://github.com/smuniharish/agloom/blob/master/examples/20_hitl.py) | Tool-call review with `HumanInTheLoopMiddleware`, and breakpoints on topology nodes, then resume |
| [21_checkpoint_resume.py](https://github.com/smuniharish/agloom/blob/master/examples/21_checkpoint_resume.py) | Conversation memory that survives restarts |
| [22_streaming.py](https://github.com/smuniharish/agloom/blob/master/examples/22_streaming.py) | Model tokens and Agloom events as they happen |
| [23_observability.py](https://github.com/smuniharish/agloom/blob/master/examples/23_observability.py) | Events to logs, metrics, callables, and Langfuse |
| [24_complete_configuration.py](https://github.com/smuniharish/agloom/blob/master/examples/24_complete_configuration.py) | Every `AgentConfig` field in a production-style configuration |

## Loop Engineering

| Example | What it shows |
|---|---|
| [25_loop_automatic_completion.py](https://github.com/smuniharish/agloom/blob/master/examples/25_loop_automatic_completion.py) | One-shot by default; early completion when judged done |
| [26_loop_multi_iteration.py](https://github.com/smuniharish/agloom/blob/master/examples/26_loop_multi_iteration.py) | Iterating until the evaluator confirms the objective |
| [27_loop_progress.py](https://github.com/smuniharish/agloom/blob/master/examples/27_loop_progress.py) | Objective progress measured by the system, not the model |
| [28_loop_retry.py](https://github.com/smuniharish/agloom/blob/master/examples/28_loop_retry.py) | Recovering from a transient failure within a retry budget |
| [29_loop_replan.py](https://github.com/smuniharish/agloom/blob/master/examples/29_loop_replan.py) | Changing approach when a validator rejects the result |
| [30_loop_refresh.py](https://github.com/smuniharish/agloom/blob/master/examples/30_loop_refresh.py) | Refreshing sources when progress stalls |
| [31_loop_stagnation.py](https://github.com/smuniharish/agloom/blob/master/examples/31_loop_stagnation.py) | Stopping early when attempts make no progress |
| [32_loop_budget.py](https://github.com/smuniharish/agloom/blob/master/examples/32_loop_budget.py) | Hard limits on tool calls, iterations, and active time |
| [33_loop_human_intervention.py](https://github.com/smuniharish/agloom/blob/master/examples/33_loop_human_intervention.py) | Pausing the loop for a person and resuming with their decision |
| [34_loop_checkpoint_resume.py](https://github.com/smuniharish/agloom/blob/master/examples/34_loop_checkpoint_resume.py) | A stopped loop continues in a new process |
| [35_loop_recursive.py](https://github.com/smuniharish/agloom/blob/master/examples/35_loop_recursive.py) | Iterations that fan out into bounded child executions |
| [36_loop_topology_adaptation.py](https://github.com/smuniharish/agloom/blob/master/examples/36_loop_topology_adaptation.py) | Switching the execution structure when results fall short |
| [37_loop_feedback.py](https://github.com/smuniharish/agloom/blob/master/examples/37_loop_feedback.py) | Evaluator feedback that steers iterations and is recorded |
| [38_loop_context.py](https://github.com/smuniharish/agloom/blob/master/examples/38_loop_context.py) | The bounded context carried between iterations |
| [39_loop_long_running.py](https://github.com/smuniharish/agloom/blob/master/examples/39_loop_long_running.py) | Streaming progress of a long multi-iteration job |

## Policies, capabilities, and composition

| Example | What it shows |
|---|---|
| [40_policy_allow_deny.py](https://github.com/smuniharish/agloom/blob/master/examples/40_policy_allow_deny.py) | Allowing and denying tool calls with an agentbarrier policy |
| [41_policy_approval.py](https://github.com/smuniharish/agloom/blob/master/examples/41_policy_approval.py) | Approvals: pause for a reviewer, then execute exactly once, or never |
| [42_policy_custom_rules.py](https://github.com/smuniharish/agloom/blob/master/examples/42_policy_custom_rules.py) | Your own rules as Python objects or versioned JSON files |
| [43_policy_mcp.py](https://github.com/smuniharish/agloom/blob/master/examples/43_policy_mcp.py) | Governing MCP tools, resources, and prompts like local tools |
| [44_policy_postgres.py](https://github.com/smuniharish/agloom/blob/master/examples/44_policy_postgres.py) | A PostgreSQL policy store shared by several processes |
| [45_capability_routing.py](https://github.com/smuniharish/agloom/blob/master/examples/45_capability_routing.py) | Capability filters, semantic ranking, and direct capability execution |
| [47_postgres_checkpointer.py](https://github.com/smuniharish/agloom/blob/master/examples/47_postgres_checkpointer.py) | A PostgreSQL checkpointer with thread authorization |

## Reference applications

Complete FastAPI and React applications, each an independent uv project with
its own `pyproject.toml`, `uv.lock`, seeded demonstration data, tests,
`compose.yaml`, and README. Run each one from its own directory as its README
describes. They read the same `EXPLABS_*` model variables.

| Application | What it demonstrates | External services |
|---|---|---|
| [Enterprise Knowledge Assistant](https://github.com/smuniharish/agloom/tree/master/examples/enterprise_knowledge_assistant) | Grounded, cited answers over enterprise documents with a pinned ReAct topology and a read-only tool policy | None; `podman compose up --build` runs it in containers |
| [QA Customer Chatbot](https://github.com/smuniharish/agloom/tree/master/examples/qa_customer_chatbot) | A grounded customer-support agent with structured drafts, feedback, and BehaviorWeave guardrails | None; `podman compose up --build` runs it in containers |
| [RCA Generator](https://github.com/smuniharish/agloom/tree/master/examples/rca_generator) | Root-cause analysis from incident events, logs, and metrics with the Pipeline topology and structured output | None; `podman compose up --build` runs it in containers |
| [Web Compliance Auditor](https://github.com/smuniharish/agloom/tree/master/examples/web_compliance_auditor) | Auditing a public URL against policies with MCP browser evidence, pgvector retrieval, and an approval-gated, exactly-once verdict | PostgreSQL with pgvector, Ollama, Node.js MCP servers; Compose file provided |
| [Engineering Change Investigator](https://github.com/smuniharish/agloom/tree/master/examples/engineering_change_investigator) | Go/no-go release decisions from engineering records and live evidence, published under approval | PostgreSQL with pgvector, Ollama, Node.js MCP servers; Compose file provided |
| [Autonomous Product Studio](https://github.com/smuniharish/agloom/tree/master/examples/autonomous_product_studio) | Building and validating a product in a private workspace with Loop Engineering, approvals, and durable background jobs | PostgreSQL with pgvector, Keycloak, Ollama, Playwright MCP; Compose file provided |
| [Continuous Evidence Lab](https://github.com/smuniharish/agloom/tree/master/examples/continuous_evidence_lab) | Keeping cited evidence current with refresh, replanning, human review, and durable background jobs | PostgreSQL with pgvector, Keycloak, Ollama, isolated Playwright browser; Compose file provided |
| [A2UI Support Desk](https://github.com/smuniharish/agloom/tree/master/examples/a2ui_support_desk) | A governed refund desk whose interface the agent renders as A2UI, with approvals and cancellation, plus a topology explorer that runs a real task with automatic or explicit selection of every topology | None; `podman compose up --build` runs it in containers |
| [AG-UI Incident Console](https://github.com/smuniharish/agloom/tree/master/examples/agui_incident_console) | An on-call agent whose runs stream to the browser as AG-UI events, with governed fleet changes and approval as an AG-UI interrupt that the client resumes | None; `podman compose up --build` runs it in containers |
| [OpenUI Analytics Studio](https://github.com/smuniharish/agloom/tree/master/examples/openui_analytics_studio) | A sales analytics agent that answers with OpenUI Lang programs, rendered progressively as charts, tables, and clickable follow-ups, with the prompt generated from the component library | None; `podman compose up --build` runs it in containers |
| [OpenUI over AG-UI Analytics Desk](https://github.com/smuniharish/agloom/tree/master/examples/openui_agui_analytics) | The same OpenUI answers carried over AG-UI events to an `@ag-ui/client` frontend, with follow-up actions sent as forwarded props | None; `podman compose up --build` runs it in containers |

The Compose files of the Web Compliance Auditor, Engineering Change
Investigator, Autonomous Product Studio, and Continuous Evidence Lab join the network of the shared
observability stack, so start that stack first (or remove the network from the
Compose file). Their READMEs use `podman compose`; `docker compose` accepts the same
arguments.

## Shared resources

| Directory | Contents |
|---|---|
| [`examples/observability`](https://github.com/smuniharish/agloom/tree/master/examples/observability) | An OpenTelemetry Collector, Prometheus with alert rules, Grafana with the Agloom Runtime dashboard, and a self-hosted Langfuse. Configure it in the repository's `.env` and start it with `podman compose --env-file .env -f examples/observability/compose.yaml up -d` (or `docker compose`). See [Observability integrations](../integrations/observability.md). |
| [`examples/keycloak`](https://github.com/smuniharish/agloom/tree/master/examples/keycloak) | The Keycloak realm bootstrap script used by the Compose files of the applications that sign users in. |
| [`examples/policies`](https://github.com/smuniharish/agloom/tree/master/examples/policies) | The versioned agentbarrier JSON policy loaded by `42_policy_custom_rules.py`. |
