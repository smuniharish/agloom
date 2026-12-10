# Examples

The repository ships standalone scripts and seven reference applications.
The [capability map](https://github.com/smuniharish/agloom/blob/master/examples/FEATURE_COVERAGE.md)
distinguishes runnable examples from app, guide, and test coverage.

## Run the scripts

```bash
git clone https://github.com/smuniharish/agloom.git
cd agloom
uv sync --locked
uv run python examples/03_planner.py
```

`uv sync` installs the default dependency groups, which include everything the
scripts need (`langchain-openai`, `python-dotenv`, and the `postgres` and
`sqlite` extras). The scripts read an OpenAI-compatible endpoint that supports
tool calling and structured output from the `EXPLABS_*` variables in `.env`;
variables already set in the environment take precedence, and `.env` is
git-ignored.

| Variable | Needed by |
|---|---|
| No credentials or external services | Examples 03, 05, 07–10, 15, 18, 21, 24, 32, 34, 39, 48, 49, 51, and 52 use scripted models |
| `EXPLABS_API_KEY`, `EXPLABS_BASE_URL`, `EXPLABS_MODEL` | Examples with a live model, such as `01_direct.py` |
| `AGLOOM_POSTGRES_URL` | Examples 44 and 47 use scripted models and a disposable PostgreSQL database |
| `AGLOOM_PODMAN_CONNECTION` | Example 50 uses a rootless connection with the image named in the script |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Optional for `23_observability.py`: exports spans and metrics over OTLP |
| `LANGFUSE_BASE_URL`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | Optional for `23_observability.py`: traces to a reachable Langfuse server |

Run `uv run pytest tests/test_examples.py` for offline checks. Add
`-m network` to run service-dependent examples after configuring their prerequisites.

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
| [15_feedback.py](https://github.com/smuniharish/agloom/blob/master/examples/15_feedback.py) | Submit, apply, and resolve a correction with in-memory feedback storage |
| [16_behavior.py](https://github.com/smuniharish/agloom/blob/master/examples/16_behavior.py) | BehaviorWeave middleware stops runaway tool use, and the loop obeys |
| [17_refresh.py](https://github.com/smuniharish/agloom/blob/master/examples/17_refresh.py) | refresh-engine re-indexes changed sources when the loop needs it |
| [18_explainability.py](https://github.com/smuniharish/agloom/blob/master/examples/18_explainability.py) | Opt-in explainability with agxai |
| [19_structured_output.py](https://github.com/smuniharish/agloom/blob/master/examples/19_structured_output.py) | Validated Pydantic objects from any agent |
| [20_hitl.py](https://github.com/smuniharish/agloom/blob/master/examples/20_hitl.py) | Tool-call review with `HumanInTheLoopMiddleware`, and breakpoints on topology nodes, then resume |
| [21_checkpoint_resume.py](https://github.com/smuniharish/agloom/blob/master/examples/21_checkpoint_resume.py) | Reopen a SQLite database and recover conversation history in a new agent |
| [22_streaming.py](https://github.com/smuniharish/agloom/blob/master/examples/22_streaming.py) | Model tokens and Agloom events as they happen |
| [23_observability.py](https://github.com/smuniharish/agloom/blob/master/examples/23_observability.py) | Events to logs, metrics, callables, and Langfuse |
| [24_complete_configuration.py](https://github.com/smuniharish/agloom/blob/master/examples/24_complete_configuration.py) | Integrated support agent with temporary policy state and in-memory checkpoints, feedback, and metrics |
| `48_triage_middleware.py` | Combine skills, clarifying questions, resource admission, and parsed tool output |
| `49_retrieval_routing.py` | Local knowledge retrieval and RetrievalLoom tool selection |
| `50_sandbox.py` | Run a fixed command in a network-disabled sandbox |
| `51_a2a_round_trip.py` | Authenticated A2A server and client round trip |

Run these scripts from a 3.0.0 development checkout. Set
`AGLOOM_PODMAN_CONNECTION` for example 50; the other three run with no
external service.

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
| [32_loop_budget.py](https://github.com/smuniharish/agloom/blob/master/examples/32_loop_budget.py) | Deterministic tool-call and iteration limits |
| [33_loop_human_intervention.py](https://github.com/smuniharish/agloom/blob/master/examples/33_loop_human_intervention.py) | Pausing the loop for a person and resuming with their decision |
| [34_loop_checkpoint_resume.py](https://github.com/smuniharish/agloom/blob/master/examples/34_loop_checkpoint_resume.py) | A new agent resumes a stopped loop from SQLite in the same process |
| [35_loop_recursive.py](https://github.com/smuniharish/agloom/blob/master/examples/35_loop_recursive.py) | Iterations that fan out into bounded child executions |
| [36_loop_topology_adaptation.py](https://github.com/smuniharish/agloom/blob/master/examples/36_loop_topology_adaptation.py) | Switching the execution structure when results fall short |
| [37_loop_feedback.py](https://github.com/smuniharish/agloom/blob/master/examples/37_loop_feedback.py) | Evaluator feedback that steers iterations and is recorded |
| [38_loop_context.py](https://github.com/smuniharish/agloom/blob/master/examples/38_loop_context.py) | The bounded context carried between iterations |
| [39_loop_long_running.py](https://github.com/smuniharish/agloom/blob/master/examples/39_loop_long_running.py) | Stream progress and stop cooperatively, without restart recovery |

## Policies, capabilities, and composition

| Example | What it shows |
|---|---|
| [40_policy_allow_deny.py](https://github.com/smuniharish/agloom/blob/master/examples/40_policy_allow_deny.py) | Allowing and denying tool calls with an agentbarrier policy |
| [41_policy_approval.py](https://github.com/smuniharish/agloom/blob/master/examples/41_policy_approval.py) | Approvals: pause for a reviewer, then run at most once, or never |
| [42_policy_custom_rules.py](https://github.com/smuniharish/agloom/blob/master/examples/42_policy_custom_rules.py) | Your own rules as Python objects or versioned JSON files |
| [43_policy_mcp.py](https://github.com/smuniharish/agloom/blob/master/examples/43_policy_mcp.py) | Governing MCP tools, resources, and prompts like local tools |
| [44_policy_postgres.py](https://github.com/smuniharish/agloom/blob/master/examples/44_policy_postgres.py) | Share policy decisions and receipts through PostgreSQL while graph checkpoints stay in memory |
| [45_capability_routing.py](https://github.com/smuniharish/agloom/blob/master/examples/45_capability_routing.py) | Capability filters, semantic ranking, and direct capability execution |
| [47_postgres_checkpointer.py](https://github.com/smuniharish/agloom/blob/master/examples/47_postgres_checkpointer.py) | Resume a PostgreSQL checkpoint in a separate process |
| `52_evidence_extensions.py` | Public extensions for capabilities, topology selection, loop evaluation, and events (offline in the 3.0.0 checkout) |

## Reference applications

Complete FastAPI and React applications, each an independent uv project with
its own `pyproject.toml`, `uv.lock`, seeded demonstration data, tests,
`compose.yaml`, and README. Run each one from its own directory as its README
describes. They read the same `EXPLABS_*` model variables.

| Application | What it demonstrates | External services |
|---|---|---|
| [Enterprise Agent Workbench](https://github.com/smuniharish/agloom/tree/master/examples/enterprise_agent_workbench) | Grounded, cited knowledge answers, a governed customer-support agent with BehaviorWeave guardrails and feedback, and structured root-cause analyses, in one app with a tab per workflow | None; `podman compose up --build` runs it in containers |
| [Engineering Evidence and Compliance](https://github.com/smuniharish/agloom/tree/master/examples/engineering_evidence_compliance) | Auditing a public URL against policies and making go/no-go release decisions from engineering records, both with MCP browser evidence, pgvector retrieval, and approval-gated, idempotent publication | PostgreSQL with pgvector, Ollama, Node.js MCP servers; Compose file provided |
| [Project Engineering Studio](https://github.com/smuniharish/agloom/tree/master/examples/project_engineering_studio) | Long-running Loop Engineering work on durable background jobs: building and validating a product in a private workspace, and keeping cited evidence current with refresh, replanning, and human review | PostgreSQL with pgvector, Keycloak, Ollama, Playwright MCP; Compose file provided |
| [A2UI Support Desk](https://github.com/smuniharish/agloom/tree/master/examples/a2ui_support_desk) | A governed refund desk whose interface the agent renders as A2UI, with approvals and cancellation, plus a topology explorer that runs a real task with automatic or explicit selection of every topology | None; `podman compose up --build` runs it in containers |
| [AG-UI Incident Console](https://github.com/smuniharish/agloom/tree/master/examples/agui_incident_console) | An on-call agent whose runs stream to the browser as AG-UI events, with governed fleet changes and approval as an AG-UI interrupt that the client resumes | None; `podman compose up --build` runs it in containers |
| [OpenUI Analytics Studio](https://github.com/smuniharish/agloom/tree/master/examples/openui_analytics_studio) | A sales analytics agent that answers with OpenUI Lang programs, rendered progressively as charts, tables, and clickable follow-ups, with the prompt generated from the component library | None; `podman compose up --build` runs it in containers |
| [OpenUI over AG-UI Analytics Desk](https://github.com/smuniharish/agloom/tree/master/examples/openui_agui_analytics) | The same OpenUI answers carried over AG-UI events to an `@ag-ui/client` frontend, with follow-up actions sent as forwarded props | None; `podman compose up --build` runs it in containers |

The Compose files of the Engineering Evidence and Compliance app and the
Project Engineering Studio join the network of the shared
observability stack, so start that stack first (or remove the network from the
Compose file). Their READMEs use `podman compose`; `docker compose` accepts the same
arguments.

## Shared resources

| Directory | Contents |
|---|---|
| [`examples/observability`](https://github.com/smuniharish/agloom/tree/master/examples/observability) | An OpenTelemetry Collector, Prometheus with alert rules, Grafana with the Agloom Runtime dashboard, and a self-hosted Langfuse. Configure it in the repository's `.env` and start it with `podman compose --env-file .env -f examples/observability/compose.yaml up -d` (or `docker compose`). See [Observability integrations](../integrations/observability.md). |
| [`examples/keycloak`](https://github.com/smuniharish/agloom/tree/master/examples/keycloak) | The Keycloak realm bootstrap script used by the Compose files of the applications that sign users in. |
| [`examples/policies`](https://github.com/smuniharish/agloom/tree/master/examples/policies) | The versioned agentbarrier JSON policy loaded by `42_policy_custom_rules.py`. |
| [`examples/verification`](https://github.com/smuniharish/agloom/tree/master/examples/verification) | Browser screenshots of the UI reference applications, referenced by their READMEs as verification evidence. |

These directories support the scripts and applications; they are not
applications themselves.
