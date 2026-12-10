# Examples

Start with a standalone script or a reference app. The
[capability map](FEATURE_COVERAGE.md) distinguishes runnable demonstrations,
reference applications, documentation, and test-only cases.

## Run the scripts

1. Install the development environment from the repository root. The default
   dependency groups include everything the examples need:

   ```bash
   uv sync --locked
   ```

2. Try a credential-free example:

   ```bash
   uv run python examples/03_planner.py
   ```

3. Check the prerequisites before trying the others:

   | Examples | Prerequisites |
   | --- | --- |
   | 03, 05, 07–10, 15, 18, 21, 24, 32, 34, 39, 48, 49, 51, 52 | Scripted models; no external service |
   | 44 and 47 | Disposable PostgreSQL database in `AGLOOM_POSTGRES_URL`; no model credentials |
   | 50 | Rootless Podman connection in `AGLOOM_PODMAN_CONNECTION` with the image named in the script |
   | Other numbered examples | Copy `.env.example` to `.env` and set `EXPLABS_API_KEY`, `EXPLABS_BASE_URL`, and `EXPLABS_MODEL` for an OpenAI-compatible endpoint supporting tools and structured output |

Run `uv run pytest tests/test_examples.py` to check example structure and run
the offline scripts. After configuring a service or backend, add `-m network`
to run the corresponding service-dependent examples.

## Execution modes and topologies

| Example | Shows |
|---|---|
| [`01_direct.py`](01_direct.py) | DIRECT execution: a simple request is answered by one model call, with no graph and no tools. |
| [`02_automatic.py`](02_automatic.py) | Automatic execution selection: one agent, the right execution for each request. |
| [`03_planner.py`](03_planner.py) | Planner: independent steps run in parallel waves, then one synthesis. |
| [`04_react_tools.py`](04_react_tools.py) | ReAct: a tool-calling agent that reasons, acts, and observes. |
| [`05_supervisor.py`](05_supervisor.py) | Supervisor: a coordinator delegates to specialist workers until the job is done. |
| [`06_pipeline.py`](06_pipeline.py) | Pipeline: fixed, ordered stages that each build on the previous output. |
| [`07_reflection.py`](07_reflection.py) | Reflection: draft, review against the request, revise until approved. |
| [`08_swarm.py`](08_swarm.py) | Swarm: peers hand control to each other without a central coordinator. |
| [`09_blackboard.py`](09_blackboard.py) | Blackboard: specialists contribute to a shared workspace in parallel. |
| [`10_hybrid.py`](10_hybrid.py) | Hybrid: compose two to four topologies in sequence. |
| [`11_recursion.py`](11_recursion.py) | Recursion: Planner steps run as bounded recursive child executions. |
| [`12_no_recursion.py`](12_no_recursion.py) | No recursion: the default keeps Planner steps as plain step agents. |

## Integrations

| Example | Shows |
|---|---|
| [`13_mcp.py`](13_mcp.py) | MCP: tools, resources, and prompts from MCP servers through an app-owned runtime. |
| [`14_context.py`](14_context.py) | Context management: ContextSage summarizes long histories without losing facts. |
| [`15_feedback.py`](15_feedback.py) | Human feedback: submit a correction, apply it on the next run, and resolve it. Uses in-memory storage. |
| [`16_behavior.py`](16_behavior.py) | Behavior guardrails: BehaviorWeave stops runaway tool use and the loop obeys. |
| [`17_refresh.py`](17_refresh.py) | Fresh sources: refresh-engine re-indexes changed data when the loop needs it. |
| [`18_explainability.py`](18_explainability.py) | Explainability: opt-in capture of what the agent did, for audit and explanation. |
| [`19_structured_output.py`](19_structured_output.py) | Structured output: validated Pydantic objects from any Agloom agent. |
| [`45_capability_routing.py`](45_capability_routing.py) | Capability routing: show each request only the capabilities it needs. |
| [`48_triage_middleware.py`](48_triage_middleware.py) | Match registered skills, clarify the request, admit or refuse a tool call, and parse its output. |
| [`49_retrieval_routing.py`](49_retrieval_routing.py) | Ground answers in local documents and rank the available tools. |
| [`50_sandbox.py`](50_sandbox.py) | Use a fixed command inside a network-disabled sandbox. |
| [`51_a2a_round_trip.py`](51_a2a_round_trip.py) | Serve an authenticated A2A endpoint and call it as another agent's tool. |
| [`52_evidence_extensions.py`](52_evidence_extensions.py) | Customize registry, router, strategy, topology, loop evaluation, and observation. |

## Persistence, people, and operations

| Example | Shows |
|---|---|
| [`20_hitl.py`](20_hitl.py) | Human in the loop: review tool calls before they run; breakpoints for debugging. |
| [`21_checkpoint_resume.py`](21_checkpoint_resume.py) | Restore conversation history in a new agent from a reopened SQLite database. |
| [`22_streaming.py`](22_streaming.py) | Streaming: model tokens and Agloom events as they happen. |
| [`23_observability.py`](23_observability.py) | Observability: events to logs, metrics, plain callables, and Langfuse. |
| [`24_complete_configuration.py`](24_complete_configuration.py) | Integrated support agent with temporary policy state and in-memory checkpoints, feedback, and metrics. |
| [`47_postgres_checkpointer.py`](47_postgres_checkpointer.py) | Verify checkpoint identity and resume a thread in a separate process. |

## Loop Engineering

| Example | Shows |
|---|---|
| [`25_loop_automatic_completion.py`](25_loop_automatic_completion.py) | One-shot by default, early completion when judged done. |
| [`26_loop_multi_iteration.py`](26_loop_multi_iteration.py) | Keep working until the evaluator confirms the objective. |
| [`27_loop_progress.py`](27_loop_progress.py) | Measure objective progress from the system, not from the model. |
| [`28_loop_retry.py`](28_loop_retry.py) | Recover from a transient failure within a retry budget. |
| [`29_loop_replan.py`](29_loop_replan.py) | Change the approach when a validator rejects the result. |
| [`30_loop_refresh.py`](30_loop_refresh.py) | When progress stalls, refresh sources before giving up. |
| [`31_loop_stagnation.py`](31_loop_stagnation.py) | Stop early when repeated attempts make no progress. |
| [`32_loop_budget.py`](32_loop_budget.py) | Deterministic tool-call and iteration limits. |
| [`33_loop_human_intervention.py`](33_loop_human_intervention.py) | Pause the loop for a person, resume with their decision. |
| [`34_loop_checkpoint_resume.py`](34_loop_checkpoint_resume.py) | A new agent resumes a stopped loop from SQLite in the same process. |
| [`35_loop_recursive.py`](35_loop_recursive.py) | Each iteration may fan out into bounded child executions. |
| [`36_loop_topology_adaptation.py`](36_loop_topology_adaptation.py) | Switch the execution structure when results fall short. |
| [`37_loop_feedback.py`](37_loop_feedback.py) | Evaluator feedback steers iterations and is recorded for review. |
| [`38_loop_context.py`](38_loop_context.py) | Each iteration sees the previous result, within bounds. |
| [`39_loop_long_running.py`](39_loop_long_running.py) | Stream multi-iteration progress and stop cooperatively; no restart recovery. |

## Policy Manager

| Example | Shows |
|---|---|
| [`40_policy_allow_deny.py`](40_policy_allow_deny.py) | Allow and deny tool calls with an agentbarrier runtime policy. |
| [`41_policy_approval.py`](41_policy_approval.py) | Pause for a human, then run at most once, or never. |
| [`42_policy_custom_rules.py`](42_policy_custom_rules.py) | Bring your own rules as Python objects or versioned JSON files ([`policies/`](policies/)). |
| [`43_policy_mcp.py`](43_policy_mcp.py) | Govern MCP tools, resources, and prompts like local tools. |
| [`44_policy_postgres.py`](44_policy_postgres.py) | Persistent policy decisions and receipts with process-local graph checkpoints. |

## Reference applications

Each application is an independent FastAPI and React project with its own
`pyproject.toml`, `uv.lock`, tests, container files, and README. Install one
with `uv sync --locked` in its directory.

| Application | What it does |
|---|---|
| [Enterprise Agent Workbench](enterprise_agent_workbench/) | Knowledge answers, customer support with BehaviorWeave guardrails, and root-cause analyses in one governed app. |
| [Engineering Evidence and Compliance](engineering_evidence_compliance/) | Policy audits of public URLs and go/no-go release decisions, with MCP evidence and governed publication. |
| [Project Engineering Studio](project_engineering_studio/) | Long-running product building and evidence curation on durable jobs with Loop Engineering and human review. |
| [A2UI Support Desk](a2ui_support_desk/) | A governed refund desk rendered as A2UI, plus a topology explorer that runs and compares every execution topology. |
| [AG-UI Incident Console](agui_incident_console/) | An on-call agent streamed over AG-UI, with governed fleet changes and approval as an AG-UI interrupt. |
| [OpenUI Analytics Studio](openui_analytics_studio/) | Sales analytics answered as OpenUI Lang, rendered as charts, tables, and clickable follow-ups. |
| [OpenUI over AG-UI Analytics Desk](openui_agui_analytics/) | The same OpenUI answers streamed over AG-UI to an `@ag-ui/client` frontend. |

Shared pieces used by the applications:

- [`observability/`](observability/): Prometheus, Grafana, and Langfuse for
  local monitoring.
- [`keycloak/`](keycloak/): the identity provider bootstrap for the
  applications that sign users in.
- [`verification/`](verification/): browser screenshots of the UI
  applications, referenced from their READMEs.
