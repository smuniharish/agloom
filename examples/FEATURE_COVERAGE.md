# Feature coverage

This matrix maps every Agloom feature to its implementation, public API,
runnable example, tests and verification evidence. Paths under `src/` are
relative to `src/agloom/`; tests are in `tests/` unless an application is
named.

```mermaid
flowchart LR
    F["Feature"] --> I["Implementation<br/>src/agloom/..."]
    F --> E["Example<br/>examples/NN_*.py"]
    F --> T["Unit tests<br/>scripted models"]
    E --> L["Live run<br/>pytest -m network"]
    F --> V["Visual<br/>reference apps,<br/>examples/verification"]
```

## How to read the columns

- **Tests**: the offline suites use scripted chat models and run in CI
  (`uv run pytest`, 100% line and branch coverage gate).
- **Live**: the example script run against a real OpenAI-compatible model with
  `uv run pytest tests/test_examples.py -m network`. Each script asserts facts
  about the answer, so a pass shows the feature working end to end.
- **Visual**: a reference application that exercises the feature in a browser,
  with screenshots in [`verification/`](verification/).
- **Status**: PASS when the tests pass and the live run passed; NOT RUN when
  a live run needs infrastructure that was not available.

Live evidence: the latest run passed all 44 scripts that need only a model
(`44 passed, 2 skipped` against `gpt-5.4` in 8 min 52 s).
`44_policy_postgres.py` and `47_postgres_checkpointer.py` were skipped
because no `AGLOOM_POSTGRES_URL` was configured.

## Execution and topologies

| Feature | Implementation | Public API | Example | Tests | Live | Visual | Status |
|---|---|---|---|---|---|---|---|
| DIRECT execution | `strategy/engine.py`, `agent/agent.py` | `create_agent`, `ExecutionMode.DIRECT` | `01_direct.py` | `test_agent.py`, `test_strategy.py` | PASS | Topology explorer (auto) | PASS |
| Automatic execution selection | `analysis/analyzer.py`, `strategy/engine.py` | `TopologyConfig(pattern=...)` | `02_automatic.py` | `test_analysis.py`, `test_strategy.py`, `test_agent.py` | PASS | `topology-explorer-auto.png` | PASS |
| ReAct | `topology/react.py` | `TopologyName.REACT` | `04_react_tools.py` | `test_topologies.py` (tool loop, interrupts) | PASS | `topology-explorer-react.png` | PASS |
| Supervisor | `topology/supervisor.py` | `TopologyName.SUPERVISOR`, `WorkerSpec` | `05_supervisor.py` | `test_topologies.py` (delegation, handoff limit, reserved names) | PASS | `topology-explorer-supervisor.png` | PASS |
| Pipeline | `topology/pipeline.py` | `TopologyName.PIPELINE` | `06_pipeline.py` | `test_topologies.py` (stages, transforms, defaults) | PASS | `topology-explorer-pipeline.png` | PASS |
| Planner | `topology/planner.py` | `TopologyName.PLANNER` | `03_planner.py` | `test_topologies.py` (waves, parallelism, plan repair, property test) | PASS | `topology-explorer-planner.png` | PASS |
| Reflection | `topology/reflection.py` | `TopologyName.REFLECTION` | `07_reflection.py` | `test_topologies.py` (early exit, revision, max rounds) | PASS | `topology-explorer-reflection.png` | PASS |
| Swarm | `topology/swarm.py` | `TopologyName.SWARM` | `08_swarm.py` | `test_topologies.py` (handoffs, limits) | PASS | `topology-explorer-swarm.png` | PASS |
| Blackboard | `topology/blackboard.py` | `TopologyName.BLACKBOARD` | `09_blackboard.py` | `test_topologies.py` (ordering, concurrency) | PASS | `topology-explorer-blackboard.png` | PASS |
| Hybrid | `topology/hybrid.py` | `TopologyName.HYBRID`, `TopologyConfig(composition=...)` | `10_hybrid.py` | `test_topologies.py` (result passing, child compiler) | PASS | `topology-explorer-hybrid.png` | PASS |
| Recursive execution | `agent/_recursion.py` | `ExecutionLimits(max_depth=...)` | `11_recursion.py`, `12_no_recursion.py` | `test_agent.py` | PASS | | PASS |
| Worker lifecycle and timeouts | `topology/_shared.py`, `topology/base.py` | `ExecutionLimits`, worker events | `05_supervisor.py`, `09_blackboard.py` | `test_topologies.py` (start, failure, cancellation, timeout, resume) | PASS | Topology explorer timelines | PASS |

### Topology explorer

The [A2UI Support Desk](a2ui_support_desk/) includes a topology explorer
(`backend/explorer.py`, frontend tab) that runs one real task through
automatic selection or any explicit topology and compares the results.

```mermaid
flowchart LR
    Q["Task"] --> M{"Mode"}
    M -- auto --> S["Agloom selects<br/>DIRECT or a topology"]
    M -- explicit --> X["react | supervisor | pipeline | planner |<br/>reflection | swarm | blackboard | hybrid"]
    S --> R["Run, stream events"]
    X --> R
    R --> C["Compare: topology, workers,<br/>tool calls, duration, answer"]
```

| Topology | Explorer unit test | Explorer live test | Browser run (live model) | Podman |
|---|---|---|---|---|
| Automatic selection | PASS | PASS | `topology-explorer-auto.png` | |
| react | PASS | PASS | `topology-explorer-react.png` | |
| supervisor | PASS | PASS | `topology-explorer-supervisor.png`: workers `order_analyst`, `policy_reviewer` | |
| pipeline | PASS | PASS | `topology-explorer-pipeline.png` | `topology-explorer-podman.png`: 3 tool calls |
| planner | PASS | PASS | `topology-explorer-planner.png` | |
| reflection | PASS | PASS | `topology-explorer-reflection.png` | |
| swarm | PASS | PASS | `topology-explorer-swarm.png`: `order_analyst` hands off to `writer` | |
| blackboard | PASS | PASS | `topology-explorer-blackboard.png`: 3 workers in parallel | |
| hybrid | PASS | PASS | `topology-explorer-hybrid.png`: react then reflection | |
| Validation and cancellation | PASS | | `topology-explorer-validation.png`, `topology-explorer-cancelled.png` | |
| Comparison and mobile layout | | | `topology-explorer-compare.png`, `topology-explorer-mobile.png` | |

In every explicit browser run the executed topology matched the requested
one.

## Loop Engineering

| Feature | Implementation | Example | Tests | Live | Status |
|---|---|---|---|---|---|
| Automatic completion | `loop/controller.py`, `loop/evaluator.py` | `25_loop_automatic_completion.py` | `test_loop.py` | PASS | PASS |
| Multiple iterations | `loop/machine.py`, `loop/runner.py` | `26_loop_multi_iteration.py` | `test_loop.py` | PASS | PASS |
| Progress measurement | `loop/signals.py` | `27_loop_progress.py` | `test_loop.py` | PASS | PASS |
| Retry | `loop/controller.py` | `28_loop_retry.py` | `test_loop.py` | PASS | PASS |
| Replanning | `loop/controller.py` | `29_loop_replan.py` | `test_loop.py` | PASS | PASS |
| Refresh (refresh-engine) | `loop/controller.py` | `30_loop_refresh.py`, `17_refresh.py` | `test_loop.py`, `test_ecosystem.py` | PASS | PASS |
| Stagnation detection | `loop/signals.py` | `31_loop_stagnation.py` | `test_loop.py` | PASS | PASS |
| Budgets | `loop/models.py`, `loop/controller.py` | `32_loop_budget.py` | `test_loop.py` | PASS | PASS |
| Human intervention | `loop/controller.py` | `33_loop_human_intervention.py` | `test_loop.py` | PASS | PASS |
| Checkpoint and resume | `loop/runner.py` | `34_loop_checkpoint_resume.py` | `test_loop.py`, `test_recovery.py` | PASS | PASS |
| Recursive iterations | `loop/runner.py`, `agent/_recursion.py` | `35_loop_recursive.py` | `test_loop.py` | PASS | PASS |
| Topology adaptation | `loop/controller.py` | `36_loop_topology_adaptation.py` | `test_loop.py` | PASS | PASS |
| Evaluator feedback | `loop/evaluator.py` | `37_loop_feedback.py` | `test_loop.py` | PASS | PASS |
| Iteration context | `loop/contracts.py` | `38_loop_context.py` | `test_loop.py` | PASS | PASS |
| Long-running progress | `loop/observer.py` | `39_loop_long_running.py` | `test_loop.py` | PASS | PASS |

The [Project Engineering Studio](project_engineering_studio/) runs Loop
Engineering in a complete application, in both its product and its evidence
workflows.

## Governance

| Feature | Implementation | Example | Tests | Live | Visual | Status |
|---|---|---|---|---|---|---|
| Allow and deny | `policy/manager.py`, `policy/_middleware.py` | `40_policy_allow_deny.py` | `test_policy.py`, `test_policy_properties.py` | PASS | AG-UI Incident Console (denied scale-up) | PASS |
| Approval, exactly once | `policy/manager.py` | `41_policy_approval.py` | `test_policy.py` | PASS | `a2ui-support-desk-approval.png`, `agui-incident-console-approval.png` | PASS |
| Custom rules and policy files | `policy/manager.py` | `42_policy_custom_rules.py` | `test_policy.py`, `test_examples.py` (policy files) | PASS | | PASS |
| Governed MCP | `policy/_visibility.py`, `capabilities/providers.py` | `43_policy_mcp.py` | `test_policy.py`, `test_mcp.py` | PASS | | PASS |
| PostgreSQL policy state | `policy/manager.py` (agentbarrier store) | `44_policy_postgres.py` | `test_policy.py` | NOT RUN (needs PostgreSQL) | Engineering Evidence and Compliance, Project Engineering Studio | PASS (tests); live NOT RUN |
| Tool argument validation | `policy/_arguments.py` | `40_policy_allow_deny.py` | `test_policy.py` | PASS | | PASS |
| Human-in-the-loop breakpoints | `agent/agent.py` | `20_hitl.py` | `test_agent.py`, `test_topologies.py` | PASS | | PASS |

## Integrations and capabilities

| Feature | Implementation | Example | Tests | Live | Status |
|---|---|---|---|---|---|
| MCP (mcp-capability-router) | `capabilities/providers.py` | `13_mcp.py` | `test_mcp.py` | PASS | PASS |
| Capability routing | `capabilities/router.py`, `capabilities/registry.py` | `45_capability_routing.py` | `test_capabilities.py` | PASS | PASS |
| Context management (contextsage) | `integrations/middleware.py` | `14_context.py` | `test_integrations.py`, `test_ecosystem.py` | PASS | PASS |
| Human feedback (feedback-manager) | `integrations/middleware.py`, `loop/` | `15_feedback.py` | `test_ecosystem.py` | PASS | PASS |
| Behaviour guardrails (behaviorweave) | `integrations/middleware.py` | `16_behavior.py` | `test_ecosystem.py` | PASS | PASS |
| Explainability (agxai) | `_runtime.py`, `agent/agent.py` | `18_explainability.py` | `test_ecosystem.py` | PASS | PASS |
| Structured output (xstructured) | `agent/agent.py` | `19_structured_output.py` | `test_agent.py` | PASS | PASS |
| Skills (agskillmanager) | `integrations/skills.py` | | `test_skill.py`, `test_integrations.py` | Offline only | PASS (tests) |
| Sufficiency, resources, parsing, retrieval, sandbox | `integrations/{sufficiency,resources,parsing,retrieval,sandbox}.py` | | `test_integrations.py`, `test_ecosystem.py` | Offline only | PASS (tests) |
| A2A server and client | `a2a.py` | | `test_a2a.py` | Offline only | PASS (tests) |

## Persistence, streaming and operations

| Feature | Implementation | Example | Tests | Live | Visual | Status |
|---|---|---|---|---|---|---|
| Checkpoints and memory | `agent/agent.py` | `21_checkpoint_resume.py` | `test_agent.py`, `test_recovery.py` | PASS | | PASS |
| PostgreSQL checkpointer | `config.py` (`CheckpointConfig`) | `47_postgres_checkpointer.py` | `test_agent.py` | NOT RUN (needs PostgreSQL) | Project Engineering Studio | PASS (tests); live NOT RUN |
| Streaming | `agent/agent.py` | `22_streaming.py` | `test_agent.py` | PASS | All four UI protocol applications | PASS |
| Observability (logs, metrics, callables, Langfuse) | `observability/` | `23_observability.py` | `test_observability.py` | PASS | | PASS |
| OpenTelemetry traces and metrics | `observability/opentelemetry.py`, `observability/telemetry.py` | `23_observability.py` | `test_opentelemetry.py` | PASS | | PASS |
| Complete configuration | `config.py` | `24_complete_configuration.py` | `test_models.py`, `test_agent.py` | PASS | | PASS |

## UI protocols in the reference applications

UI protocols are not Agloom dependencies. These applications show Agloom
runs driving each protocol with its official SDK.

| Application | Protocol | Unit tests | Live test | Browser (dev) | Podman | Screenshots |
|---|---|---|---|---|---|---|
| [A2UI Support Desk](a2ui_support_desk/) | A2UI v1.0 | PASS | PASS | PASS | PASS | `a2ui-support-desk-*.png` |
| [AG-UI Incident Console](agui_incident_console/) | AG-UI 1.x | PASS | PASS | PASS | PASS | `agui-incident-console-*.png` |
| [OpenUI Analytics Studio](openui_analytics_studio/) | OpenUI Lang | PASS | PASS | PASS | PASS | `openui-analytics-studio-*.png` |
| [OpenUI over AG-UI Analytics Desk](openui_agui_analytics/) | OpenUI Lang over AG-UI | PASS | PASS | PASS | PASS | `openui-agui-analytics-*.png` |

The browser checks run with Playwright against the live model. They assert
that the rendered figures match the dataset, that a clicked follow-up becomes
a new turn, that history survives a reload, and that the console has no
errors.

## Failure scenarios

Every row names the tests that inject the failure and assert the outcome. The
studio is `project_engineering_studio/tests/`, the evidence app is
`engineering_evidence_compliance/tests/`, and the explorer is
`a2ui_support_desk/tests/test_explorer.py`. Tests marked *PostgreSQL* run
against a real database when its test URL is set.

```mermaid
flowchart LR
    F["Injected failure"] --> K{"Kind"}
    K -- "model or tool" --> E["ExecutionError<br/>status FAILED"]
    K -- "checkpoint store" --> R["Original error<br/>ExecutionFailed event"]
    K -- "limit or stop" --> T["ExecutionTerminated<br/>PARTIAL or TERMINATED"]
    K -- "cancel" --> C["CancelledError<br/>status CANCELLED"]
    K -- "approval" --> P["Interrupt<br/>status PAUSED"]
```

| Scenario | Expected outcome | Evidence |
|---|---|---|
| Model failure | `ExecutionError` with the cause; run reported `FAILED` | `test_agent.py::test_model_failures_are_wrapped` |
| Tool failure | `ExecutionError` with the cause; run reported `FAILED` | `test_agent.py::test_tool_failures_fail_the_run` |
| Network failure | Reported, never a hang or a false success | `test_opentelemetry.py::test_unreachable_otlp_endpoint_does_not_block_shutdown`; evidence app `compliance/test_audits.py::test_unreachable_page_is_reported_for_review`; studio `evidence/test_store.py::test_unreachable_embedding_service_does_not_return_a_vector` |
| Database failure | Original error propagates; `ExecutionFailed` emitted; readiness reports it without details | `test_agent.py::test_checkpoint_store_failures_propagate_and_report_failed`; studio `product/test_api.py::test_readiness_reports_an_unavailable_database_without_details` |
| Checkpoint failure and crash between steps | No lost or repeated feedback; work resumes from the last checkpoint | `test_integrations.py::test_crash_after_claim_is_checkpointed`, `test_crash_after_acknowledge_before_checkpoint`, `test_crash_before_mark_handled`; `test_recovery.py::test_a_crashed_run_resumes_in_a_new_process_without_repeating_work` |
| Worker crash | The job resumes from its checkpoint | studio `product/test_execution.py::test_crashed_run_continues_from_its_checkpoint`, `evidence/test_runner.py::test_crashed_run_continues_from_its_checkpoint`; *PostgreSQL*: `product/test_postgres.py::test_hard_killed_worker_resumes_from_its_checkpoint`, `evidence/test_postgres.py::test_crashed_worker_resumes_from_the_postgres_checkpoint` |
| Stalled job | Returned to the queue and run | studio `evidence/test_runner.py::test_stalled_jobs_are_returned_to_the_queue`; *PostgreSQL*: `evidence/test_postgres.py::test_stalled_jobs_are_recovered_and_run` |
| Cancellation | `CANCELLED`, workers report cancellation, approvals withdrawn | `test_agent.py::test_async_cancellation_is_reported_as_cancelled`; `test_topologies.py::test_cancelled_async_workers_report_cancellation`; `test_a2a.py::test_executor_propagates_cancellation_and_publishes_canceled_state`; studio `product/test_runs.py::test_cancelling_a_paused_run_rejects_its_pending_release` |
| Timeout | Workers stop at their timeout | `test_topologies.py::test_async_workers_are_cancelled_at_their_timeout`, `test_sync_workers_stop_at_the_next_boundary_after_their_timeout`; `test_internals.py::test_depth_children_and_deadline` |
| Retry exhaustion | Retries, then fails the run | `test_loop.py::test_retry_after_failed_iteration`; studio `evidence/test_runner.py::test_transient_failures_retry_then_fail_the_run`, `product/test_execution.py::test_failures_outside_the_loop_retry_then_fail_the_run` |
| Human approval | Pauses; executes exactly once after approval, never after rejection | `test_agent.py::test_parallel_approvals_resume_together`; studio `product/test_runs.py::test_release_waits_for_approval_then_publishes_exactly_once`, `test_rejected_release_ends_the_run_without_publishing`; `agui_incident_console/tests/test_app.py::test_cancelled_interrupt_rejects_the_change` |
| Resume | Continues without resetting budgets or repeating work | `test_loop.py::test_budget_survives_pause_and_process_restart`, `test_async_resume_at_the_iteration_limit`; `test_topologies.py::test_paused_workers_restart_on_resume_without_a_terminal_event` |
| Partial completion | `ExecutionTerminated` with the partial answer, never `COMPLETED` | `test_loop.py::test_iteration_limit_is_partial_not_completed`, `test_invoke_raises_with_the_partial_answer`, `test_stopped_without_a_result_is_terminated`; `test_opentelemetry.py::test_terminated_executions_report_their_status` |
| Recursion exhaustion | Depth and child limits enforced | `test_agent.py::test_child_limits`, `test_long_tool_loops_use_langgraphs_recursion_limit`; `test_topologies.py::test_handoff_limit_forces_synthesis` |
| Resource exhaustion | Budgets and output limits stop the run truthfully | `agui_incident_console/tests/test_app.py::test_exhausted_budget_is_an_error_not_a_false_success`; `test_ecosystem.py::test_sandbox_tool_limits_output`; studio `product/test_runs.py::test_loop_budget_without_a_release_fails_the_run` |
| Client disconnection | The run is closed and its slot released | explorer `test_cancelled_run_releases_its_slot`, `test_runs_that_never_stream_or_fail_to_prepare_release_their_slot` |
| Concurrent execution | Limits enforced atomically; shared providers safe | explorer `test_concurrent_admission_never_exceeds_the_limit`; `test_opentelemetry.py::test_agents_share_one_telemetry_provider_concurrently`; studio `product/test_store.py::test_concurrent_scheduling_creates_exactly_one_active_run` |
| Duplicate submission | One job and one effect per idempotency key | `test_policy.py::test_duplicates_wait_for_the_running_call_and_replay_it`; studio `evidence/test_app.py::test_admission_queues_one_job_per_idempotency_key`, `product/test_runs.py::test_idempotency_key_returns_the_existing_run` |
| Process restart | State, budgets, and refresh state survive | `test_loop.py::test_budget_survives_pause_and_process_restart`; studio `evidence/test_accuracy.py::test_restore_and_timeline_entries_survive_restarts`; *PostgreSQL*: evidence app `changes/test_postgres.py::test_refresh_state_survives_restarts` |
