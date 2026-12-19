# Changelog

All notable changes to Agloom are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

The changes below are planned for Agloom 3.0.0. That version has not been
released: no tag or package exists yet, and the entries stay here until the
maintainer publishes it.

### Breaking

- `create_agent` takes a single `AgentConfig`. Its sections group the former
  keyword arguments: `TopologyConfig` (`pattern`, `composition`, `workers`,
  `stages`, `max_reflections`, `strategy`, `compiler`), `CapabilityConfig`
  (`objects`, formerly `capabilities`, plus `registry`, `router`, `mcp`),
  `CheckpointConfig` (`checkpointer`, `authorizer`, `interrupt_before`,
  `interrupt_after`), `LoopConfig` (`policy`, `observer`, `evaluator`,
  `controller`), and `ObservabilityConfig` (`observers`, `explainability`).
  Configurations are frozen, reject unknown fields, and validate
  contradictions when they are built (raising Pydantic's `ValidationError`);
  runtime objects such as models and checkpointers are excluded from
  serialization and `repr`. `WorkerSpec`, `PipelineStage`, and `LoopPolicy`
  reject unknown fields too.
- Agloom-owned continuation, loop, routing, capability execution, structured
  output, policy execution, A2A, and integration factory operations use typed
  request/configuration objects. Legacy forms warn and delegate to the same
  implementation. LangChain Runnable and A2A SDK callback signatures remain
  unchanged.
- `PrometheusObserver` and the `prometheus-client` dependency are removed.
  OpenTelemetry is the only instrumentation: export OTLP to an OpenTelemetry
  Collector and let Prometheus scrape it. Metric names and labels follow the
  OpenTelemetry instruments, for example `agloom_executions_total{agloom_execution_status}`,
  and policy metrics no longer carry the unbounded `tool` label.
- The `opentelemetry` extra is removed: `opentelemetry-api`,
  `opentelemetry-sdk`, and `opentelemetry-exporter-otlp-proto-grpc` are core
  dependencies.
- A2A requests from unauthenticated callers are rejected. Mount the handler
  behind authentication middleware, pass `A2AUser` in in-process contexts, or
  opt out with `allow_anonymous=True`.
- A2A conversations run on an Agloom thread derived from the tenant, caller,
  and `context_id` instead of the raw `context_id`; checkpoints written by
  earlier versions under the raw ID are not resumed.
- `invoke`, `ainvoke`, `resume`, and `aresume` raise `ExecutionTerminated`
  (carrying the `LoopResult`) when a loop stops without completing its
  objective, for example at its iteration, time, or tool-call limit, instead
  of returning the latest answer as if it had succeeded. `invoke_loop` and
  `ainvoke_loop` keep returning the result; read `LoopResult.status`. Such
  runs emit `ExecutionTerminated` instead of `ExecutionCompleted`, and a run
  whose loop failed emits `ExecutionFailed`, including streams.
- `LoopPolicy` rejects a `history_limit` smaller than `oscillation_window`.
  Oscillation detection inspects that many history entries, so such a policy
  silently never detected oscillation.
- `invoke`, `invoke_loop`, `stream`, and `resume` reject an agent with any
  component that only runs asynchronously before any model, tool, or policy
  work starts, raising a `ConfigurationError` that names the component and
  the asynchronous API to use. This covers tools, middleware, routers and
  their retrievers, rerankers, embeddings and filters, loop components, MCP
  capabilities, and the asynchronous integrations. Previously such runs
  could fail midway. `route_capabilities` likewise rejects an asynchronous
  router, and `execute_capability` an asynchronous capability.
- Worker deadlines (`ExecutionLimits.worker_timeout`) require asynchronous
  execution. Sync APIs reject them before any work starts instead of allowing
  a blocking worker to outlive its deadline.
- Provider-native tools are rejected before the model call whenever
  `LoopPolicy.max_tool_calls` is finite. Explicitly set `max_tool_calls=None`
  to allow a hosted tool without an execution cap while still reporting usage.
- `CapabilityDescriptor` validates its fields: `kind` must be a
  `CapabilityKind` (or its value) and is normalized to the enum, and
  `metadata["aliases"]` must be a string, a sequence of strings, or `None` and
  is normalized to a tuple. Invalid descriptors raise `ConfigurationError`.
- Loop contracts are strict. Execution signals (`retryable`,
  `refresh_required`, `replan_required`, `human_intervention_required`) and
  `LoopObservation`'s boolean fields accept only booleans, so a model's
  `"false"` is rejected instead of read as true. A failed `LoopObservation`
  cannot report objective progress, completion, quality, or validation, and
  an evaluation of a failed iteration cannot report progress or completion
  (`LoopEvaluationError`). A terminal `LoopDecision` requires a termination
  reason that matches its action, and a continuing decision cannot carry one.
- `create_a2a_agent_card` rejects skill input or output modes other than
  `text/plain`, the only content the Agloom executor handles; cards
  previously could advertise images, files, or audio it would drop.

### Added

- `ExecutionStatus` and `LoopResult.status` report whether a run completed,
  stopped with a partial answer, terminated, failed, or paused, and the
  `ExecutionTerminated` exception and event carry that status.
- Official A2A SDK adapters for policy-bound server execution, in-process
  dispatch, and a bounded remote-client tool, supporting text messages and SDK
  task/artifact responses. `create_a2a_agent_card` builds a spec-complete card,
  `create_a2a_handler` accepts `authorize=`, push-notification stores and
  senders, and SDK plugins, and `A2AUser` identifies in-process callers. HTTP
  interoperability, caller isolation, and W3C trace propagation are tested with
  the SDK client and Starlette routes.
- `Telemetry` and `TelemetryConfig` build application-owned OpenTelemetry
  tracer and meter providers (service resource, OTLP gRPC export with secret
  headers, sampling ratio, extra readers and processors) without installing
  them globally; `telemetry.observer()` can be shared by many agents, and
  `force_flush()` and an idempotent `shutdown()` release the exporters.
- An OpenTelemetry observer with `agloom.execution` spans that nest under the
  host's current span, payload-free `agloom.event` child spans, and run,
  event, policy, loop, and worker metrics, without configuring or shutting
  down host-owned providers.
- Worker lifecycle events (`WorkerStarted`, `WorkerPaused`,
  `WorkerResumed`, `WorkerCompleted`, `WorkerFailed`, `WorkerCancelled`,
  `WorkerTimedOut`) for Supervisor, Swarm, and Blackboard workers, with the
  `agloom.workers` counter and `agloom.worker.duration` histogram. Every
  worker execution ends in exactly one terminal or paused event, and
  `ExecutionLimits.worker_timeout` bounds each worker's wall-clock time.
- A crash-recovery test that kills the process mid-run and resumes the
  thread from a SQLite checkpoint in a new process, sync and async, without
  repeating completed tool calls.
- Continuous integration for Python 3.12–3.14: Ruff, Pyrefly, tests with a
  100% coverage gate, a strict documentation build, and a package build.
- Distribution verification: `scripts/check_dist.py` holds the wheel and sdist
  to an explicit inventory (package, tests, README, LICENSE, CHANGELOG,
  SECURITY), rejects caches, bytecode, virtual environments, build outputs,
  nested archives, environment and credential files, links, duplicate entries,
  and unsafe paths, verifies every wheel RECORD hash, and checks that the
  file names, METADATA, PKG-INFO, CHANGELOG, and SECURITY agree on the
  version. `scripts/check_installed.py` confirms a clean wheel installation
  imports from site-packages, not the source tree.
- Regression fixes for tool argument validation: raw string normalization,
  undeclared extra rejection, canonical aliases, and non-finite number rejection.
- `agloom.integrations`, exported from `agloom`, plugs every ecosystem package
  into `create_agent`: `SkillsMiddleware` (agskillmanager),
  `SufficiencyMiddleware` (sufficiency-engine), `ResourceAdmissionMiddleware`
  (resourcera), `ToolOutputParsingMiddleware` (parsefabric),
  `RetrievalLoomCapabilityRouter` (retrievalloom), `sandbox_tool` (isolattice),
  and the `context_middleware` (contextsage) and `behavior_middleware`
  (behaviorweave) builders. They import their package on first use and are
  async only.
- The A2UI Support Desk reference application: a governed refund desk whose
  interface the agent renders as A2UI v1.0 messages, with approvals,
  cancellation, and a topology explorer that runs a real task with automatic
  selection or any explicit topology and compares the results.
- The AG-UI Incident Console reference application: an on-call agent whose
  runs stream to the browser as AG-UI events, with governed fleet changes,
  approval as an AG-UI interrupt that the client resumes, and a bounded tool
  budget reported as a run error.
- The OpenUI Analytics Studio reference application: a sales analytics agent
  that answers with OpenUI Lang programs rendered progressively as charts,
  tables and follow-ups, with the OpenUI prompt generated from the component
  library at build time and server-owned history.
- The OpenUI over AG-UI Analytics Desk reference application: the same
  OpenUI answers carried over AG-UI events to an `@ag-ui/client` frontend,
  with follow-up actions sent as forwarded props.
- `agloom.async_only` declares a tool, capability, router, middleware, or
  loop component (or a method or class of one) as runnable only
  asynchronously, for cases where its synchronous entry point cannot be
  recognized by inspection. Synchronous APIs reject declared components up
  front.
- `Agent.persistent` reports whether the agent keeps conversation history
  (it has a checkpointer). `AgloomAgentExecutor` and `create_a2a_handler`
  accept `require_history=True` to refuse construction for a stateless agent.
- `RetrievalLoomCapabilityRouter` accepts `max_catalogs` (default 8) and
  exposes `collections` and `aclose()`; see Fixed.

### Changed

- The capability inventory shown to task analysis separates model-callable
  `tools` from `runtime_capabilities` (application services, MCP resources,
  and MCP prompts), which the application invokes, so analysis no longer
  plans work around capabilities the agent cannot call.
- Prompts mark untrusted content consistently: the request, conversation,
  worker contributions, plans, step results, evaluator feedback, error
  messages, and previous answers are placed in `<data>` blocks whose nested
  tags are escaped, with a notice that no block can override instructions,
  policies, or tool permissions. Worker and stage roles drafted by task
  analysis are marked as such and ranked below every other instruction, and
  Supervisor and Swarm rosters are data. Only the request and a worker's
  assignment (a Planner step or a Supervisor delegation) are marked as the
  work to accomplish. The loop evaluator receives the
  configured success criteria in its system prompt instead of the payload.
- `FINISH` and `STOP` are defined in `agloom.models`, where `ArchitectureSpec`
  validates them; the topology modules still export them.
- agskillmanager 3.x and isolattice 0.3 are core dependencies.
- mcp-capability-router 3.0.1 is installed from PyPI; the reference
  applications no longer build it from a local checkout.
- The package is built with `uv_build` instead of Hatchling.
- `import agloom` no longer loads the OTLP gRPC exporters or numpy: the
  exporters load when `TelemetryConfig.otlp_endpoint` is set, and NumPy
  loads when LangChain's agent middleware or vector store is first used.
- Dependencies require XStructured 1.0.2, LangChain 1.7.0, `langchain-core`
  1.9.5, LangGraph 1.3.3, Pydantic 2.14.4, and OpenTelemetry 1.45.3 or newer;
  NumPy is no longer a direct dependency, and `protobuf`, which the A2A
  adapters import directly, is declared instead of arriving transitively.
- Refreshed the Python lockfiles from PyPI and adapted to XStructured 1.0.2
  without changing the agent API. The reference applications now require
  FastAPI 0.165.2 or newer, which supports OpenTelemetry 1.46 logging without
  the previous compatibility pin.
- Updated agxai to 2.0.2 with SkillManager 3.0.1, Refresh Engine 3.0.0,
  Feedback Manager 0.4.0, ContextSage 2.0.2, and Sufficiency Engine 2.0.1.
  Examples use the new runtime configuration objects, and the reference apps
  use the new refresh transaction, capability registry, and provenance lookup
  contracts without changing stored data.
- Updated the reference app npm lockfiles and moved all seven frontend
  compilers to TypeScript 7.1.
- The reference observability stack routes metrics through an OpenTelemetry
  Collector, and its alerts and Grafana dashboard use the OpenTelemetry metric
  names, with new worker panels and a worker-timeout alert.
- The `postgres` extra installs psycopg's bundled libpq; the separate
  `postgres-binary` extra is removed.
- `agloom.execution.duration` and `agloom.worker.duration` advise
  second-scale histogram buckets (0.1 s to 30 min) instead of the SDK defaults.
- Observer events keep `topology` in their payload as well as on
  `AgentEvent.topology`, matching the `stream_mode="custom"` chunks; for
  example, `TopologySelected` reports `payload["topology"]` for an explicit
  pattern.
- The package description, keywords, README, and documentation describe
  Agloom by its capabilities: adaptive execution and orchestration for
  autonomous AI agents. LangChain and LangGraph are documented as the
  underlying runtime and integration ecosystem.
- The seven domain reference applications are consolidated into three, each
  with one backend, frontend, lockfile, test suite, and Compose file: the
  Enterprise Agent Workbench (Enterprise Knowledge Assistant, QA Customer
  Chatbot, RCA Generator), Engineering Evidence and Compliance (Web
  Compliance Auditor, Engineering Change Investigator), and the Project
  Engineering Studio (Autonomous Product Studio, Continuous Evidence Lab).
  Together with four protocol demos, there are seven reference applications.
  CI runs each application's backend tests and frontend build.

### Fixed

- The observability stack's `apps` profile no longer supplies a default
  Workbench review token. Feedback resolution stays disabled until a token
  is explicitly configured.
- RetrievalLoom capability routers wait for in-flight routes and eviction
  cleanup before closing their collections. Shutdown rejects new routes and
  can be retried after interruption or a collection cleanup failure.
- `Agent.close()` shuts down observers even if the explainability flush fails;
  it still reports the original error to the caller.
- Closing an Agloom stream early closes its underlying graph stream immediately
  rather than relying on generator finalization.
- The A2UI Support Desk rejects actions whose context identifies a different
  surface and only subscribes to events when streaming starts.
- Project Engineering Studio restores the previous release if syncing the
  publication swap reports an error.
- The AG-UI console and OpenUI/AG-UI studio display the current streamed
  delta; single-chunk answers no longer disappear from the incident console.
- Calling a consequential tool or capability synchronously when it only runs
  asynchronously (an `async def` tool, the A2A remote tool, or the sandbox
  tool) raises `CapabilityResolutionError` before the action is recorded,
  instead of leaving an action with an unknown outcome that needed operator
  reconciliation.
- A model call of a tool the agent does not have, matched by an approval rule,
  is handled as a policy denial according to `on_denied` instead of aborting
  the run with a `PolicyConfigurationError`.
- `invoke(Command(resume=...))` on an agent without a checkpointer raises
  `ConfigurationError`, like `resume`, instead of LangGraph's `RuntimeError`.
- The default loop evaluator measures progress against the last measured
  progress, so a failed iteration no longer hides a regression or a stagnating
  objective from the next successful iteration.
- `ToolOutputParsingMiddleware` is best effort for every parser error, not only
  parse-fabric errors: an unexpected parser failure or timeout leaves the tool
  output unchanged instead of failing the tool call.
- The `ExecutionLimits.max_execution_time` documentation states that the limit
  is checked as recursive children start and finish and does not interrupt a
  running child.
- Human feedback is claimed when an iteration starts and marked handled only
  after the run's checkpoint writes are flushed. Feedback acknowledged by a run
  that crashed before it was checkpointed is claimed again, and feedback
  already applied is never applied twice after a resume or restart.
- Policy argument checks accept tools whose arguments contain nested Pydantic
  models; nested values are judged by their raw field values, so a JSON-only
  serializer cannot hide them from the policy.
- The engineering investigator's PostgreSQL capability registry implements the
  mcp-capability-router 3.0 `list(RegistryListRequest)` contract.
- The product studio's 0004 downgrade drops every procrastinate type,
  including types added by newer procrastinate releases.
- An `interrupt_before` or `interrupt_after` name that is not a node of the
  pinned topology raises a `CompilationError` that lists the unknown names and
  the topology's valid nodes, instead of a generic compilation failure.
- An invalid explicit topology, such as a Supervisor without workers, raises a
  `ConfigurationError` with Pydantic's plain message (for example "the
  supervisor topology requires workers") instead of the full validation dump.
- A consequential call that reuses an idempotency key with different arguments
  (agentbarrier's `ActionBindingError`) is reported as a `ToolCallDenied`
  event and handled by the configured denial behaviour instead of failing the
  run.
- A2A server input text is limited to 32,000 characters, the same limit the
  remote-client tool applies; longer messages are rejected as invalid
  parameters.
- With a checkpointer, tool calls that finished before an iteration paused or
  crashed count toward the loop's tool-call budget and recorded usage after it
  resumes. Each finished call is recorded durably in the iteration's own
  checkpoint namespace, and a call interrupted by a pause is counted once.
- An agent invoked inside another Agloom run, for example from a tool, nests
  its `agloom.execution` span under the calling execution span, across
  observer instances. `ExecutionStarted` carries the caller's `parent_run_id`,
  which the span records as `agloom.parent_run.id`.
- Swarm's `max_handoffs` counts peer-to-peer transfers only. The first peer's
  turn is not a handoff, so a Swarm runs at most `max_handoffs + 1` peer turns;
  a peer that hands off after the budget is spent finishes the run. Previously
  the first turn consumed one handoff.
- A model-callable `TOOL` descriptor registered only in a custom
  `CapabilityRegistry`, including one registered after the agent was created,
  is offered to the model and executes through the policy-governed tool path.
  Previously routing could select it while the model could not call it. A
  `TOOL` descriptor whose value is not a LangChain tool of the same name raises
  `ConfigurationError`, and capabilities hidden by policy are not routed.
- MCP tool names are collision-resistant. Names that are already valid and
  unambiguous stay `<server>__<tool>`; any name that must be sanitized,
  shortened, or would be ambiguous gets a 12-character digest of the original
  server and tool identity. Two MCP capabilities can no longer silently share
  a name, and an MCP tool whose name collides with a local capability raises
  `ConfigurationError`. Policy rules that referenced a sanitized MCP tool name
  must use the new name. A tool whose own name ends like a digest always gets
  a digest, so a server cannot publish a tool that impersonates another
  server's digest-qualified name, and the router and agent catalogs reject two
  capabilities with the same name, including ones supplied by a custom
  `CapabilityRegistry`, with a `ConfigurationError` instead of keeping one of
  them.
- A consequential tool that raises after it started is held for operator
  reconciliation whatever the exception type, including Agloom errors such as
  `ConfigurationError` raised by application tools. Outcomes are classified by
  whether the action started, not by the exception class, so a failure before
  the tool runs still leaves no unknown outcome, and an interrupted action is
  never run twice.
- A reconciled result is passed to the model in full. Stored tool results use
  an explicit envelope, so an operator-reconciled JSON object with its own
  `content` or `status` keys, such as
  `{"content": "Refund confirmed", "refund_id": "RF-9"}`, keeps every field.
  Results stored by 1.0 still decode.
- `BoundedCache`, shared by the skills and sufficiency integrations across
  concurrent invocations, is thread-safe, and a size below one raises
  `ConfigurationError`.
- Async-only tools are recognized however they are built: `StructuredTool`s
  with only a coroutine, custom `BaseTool`s whose synchronous entry point is a
  coroutine or declared `async_only`, and wrapped or partial functions.
  Synchronous `BaseTool`s and tools that support both modes are not
  misclassified. A rejected synchronous call never records an action or runs.
- A failed loop iteration keeps the last successful objective-progress
  baseline instead of overwriting it.
- Loop convergence compares a fingerprint of the whole result, including
  structured content, tool calls, and loop signals, instead of the first
  20,000 characters of its text, so an identical answer with new progress is
  not a convergence.
- Oscillation detection includes the current iteration, so progress in it
  prevents an oscillation stop.
- Every `LoopDecision`, including those of custom controllers, is held to the
  `LoopPolicy` before it applies: forbidden retries, replans, refreshes,
  topology changes, and human interventions, and continuations past the
  retry, replan, duration, or tool-call budgets, stop the loop with a typed
  termination reason. A terminal decision always produces a terminal state.
- An exhausted recursion budget (depth, child count, or recursive deadline)
  is not retried by the default loop controller.
- A worker that finishes after its deadline reports `WorkerTimedOut` once
  and raises `WorkerTimeoutError` instead of reporting completion.
- Partial-backed `StructuredTool` functions and coroutines can be invoked
  through the agent graph on Python 3.12 and 3.13 without losing runtime
  annotations or mutating application-owned tools.
- `ArchitectureSpec` enforces unique worker and stage names and reserved
  worker names when built directly, not only through `AgentConfig`, and its
  cache key hashes stage transforms by identity, so unhashable callables
  work.
- A configured MCP runtime no longer suppresses validation of every unknown
  consequential tool name: only names an MCP tool can have are deferred to
  the runtime catalog, so a misspelled local tool is reported.
- The A2A executor passes a conversation thread only to checkpointed agents
  and documents that agents without a checkpointer answer each message
  statelessly. Threads stay isolated per tenant, caller, and context.
- `ResourceAdmissionMiddleware` translates only admission failures; an
  `AdmissionRejectedError` raised by the model or tool it wraps propagates
  unchanged.
- `RetrievalLoomCapabilityRouter` keeps at most `max_catalogs` capability
  catalogs indexed, indexes concurrent requests for one catalog once, purges
  evicted collections once no call uses them, retries failed or cancelled
  purges, and purges the rest on `aclose()`. Previously every catalog change
  added a collection that was never removed.
- `CapabilityDescriptor.metadata`, `AgentEvent.payload`, and
  `LoopObservation.metadata` are deeply read-only: nested dictionaries,
  lists, and sets can no longer be changed through the caller's references or
  the returned values. Runtime state such as `Agent` and loop budgets stays
  mutable.
- Reference applications:
  - Engineering Evidence and Compliance requires bearer-token authentication
    (`API_PRINCIPALS`). The reviewer is the authenticated principal, and
    requesters cannot approve their own decisions. Records are isolated per
    tenant. Browser navigation goes through an egress proxy that checks every
    request, redirect, and resolved address against the IANA special-purpose
    address registries, so private, loopback, link-local, CGNAT,
    documentation, metadata, and NAT64- or 6to4-embedded targets, alternate
    IP spellings, and DNS rebinding are refused. Hosts listed in
    `EGRESS_INTERNAL_HOSTS` may reach only private-use, unique-local, or
    loopback addresses, never the other special-purpose ranges, and the proxy
    verifies the connected peer is the address it checked. The proxy refuses
    ambiguous HTTP framing (conflicting or malformed Content-Length,
    Transfer-Encoding, oversized or truncated bodies, malformed request
    lines and headers) before connecting upstream, and times out stalled
    requests and responses. WebRTC is restricted to proxied connections, so it
    cannot send UDP around the proxy.
  - Project Engineering Studio:
    - The release inventory includes every file and refuses links, special
      files, and oversized or non-portable entries instead of skipping them.
      Workspace writes accept only UTF-8 text of supported release types
      within the size limit, never follow links, and cannot reach `.agloom`.
    - Publication is staged, verified, and swapped atomically, with the
      previous release restored on failure and interrupted publications
      recovered. It re-inventories the run under the project lock and copies
      exactly the approved file set, so files added or changed after
      approval are never published.
    - A run that started from an older release than the active one is
      refused with a recorded `publication_conflict` instead of overwriting
      the newer release. The new `rebase_workspace` tool merges the newer
      release, and approval is bound to the exact candidate fingerprint and
      rebase, so a changed or rebased candidate needs a new approval.
    - Evidence refresh detects deleted sources and removes them from the
      index, and a failed refresh is redone on retry.
    - Published evidence is bound to immutable, content-addressed source
      snapshots (revision, URI, SHA-256, and body) per tenant, so editing or
      deleting a source never changes a published run. Migrations `0002` and
      `0003` add the snapshots and the run's base release; both downgrade.
    - Stalled jobs consume retry attempts.
    - The browser proxy also checks embedded IPv4 addresses and ports, and
      the browser's WebRTC is restricted to proxied connections (the
      `--force-webrtc-ip-handling-policy` switch alone is ignored by Chrome
      for Testing).
  - The AG-UI and OpenUI applications release a thread when its client
    disconnects or a request is rejected, and bound message history.
  - The A2UI support desk and the AG-UI console render only http, https, and
    mailto links from agent markdown.
  - The workbench evicts idle conversations instead of refusing new ones, and
    has no default review token.
  - Internal error text is no longer returned to clients.
  - Every frontend is served by unprivileged nginx with security headers, and
    published ports bind to localhost.

### Security

- The default A2A task store now isolates tasks by tenant and user name, so
  matching user names in different tenants no longer share tasks. Checkpoint
  IDs are unchanged.
- Provider-native tools, such as tool definitions passed as dictionaries that
  the model provider executes itself, are governed. They are never offered to
  a run whose tools are withheld (`tools_withheld()` and direct execution).
  With a `PolicyManager`, a provider-native tool is offered only when the
  policy allows every call of it unconditionally and it is not declared
  consequential; otherwise the model call fails with a
  `PolicyConfigurationError` before the model is contacted, because Agloom
  cannot check arguments, ask for approval, or reconcile a call that runs at
  the provider. Provider-executed calls count against the loop's tool-call
  budget.

### Documentation

- A new Agloom logo, in the same family style as agxai, is used by the
  documentation site and the README. The README now introduces the project
  with badges, the problems it solves, highlights, policy and loop examples,
  the execution patterns, and the reference applications.
- `SECURITY.md` lists 1.0.x (1.0.0 on PyPI) as the supported line, states that
  3.0.0 is unreleased and that 1.0.1 was never published, names the checkpoint
  authorizer by its API (`CheckpointConfig(authorizer=...)`), and documents
  skill instructions registered for `SkillsMiddleware` as a trusted
  instruction source whose provenance the application must control.
- Loop Engineering, memory, and limits pages describe durable tool-call
  accounting across pauses and crashes, re-execution of interrupted calls, and
  which time counts against `max_duration`.
- The policy-writing guide documents the governance guarantees and limitations
  of provider-native tools.
- Consequential tools are described by what Agloom actually guarantees instead
  of "exactly-once" execution: durable idempotency per business key, at most
  one automatic execution, replay of recorded results, and unknown outcomes
  held for operator reconciliation. A new *Execution guarantees* section on the
  policies page covers each stage, the crash windows around an external
  effect, the shared-store and execution-lease requirements, and why a single
  external effect also needs a downstream operation that is idempotent on the
  same key. README, security policy, guides, examples, reference applications,
  diagrams, and the agent skill use the same wording.

### Tooling

- CI pins uv 0.13.13 (as does the Read the Docs build), audits the locked
  runtime dependencies with pip-audit, and checks the wheel and sdist contents
  with `scripts/check_dist.py`. Dependabot proposes weekly GitHub Actions and
  uv updates.
- `scripts/check_dist.py` accepts only regular files and directories in a
  wheel: symbolic links, FIFOs, sockets, block and character devices, unknown
  file types, DOS volume labels, and entries whose type contradicts their name
  are rejected, while archives without Unix file types, such as those written
  on Windows, are still accepted.
- CI runs the PostgreSQL tests of the evidence-compliance and project studio
  reference applications against a pgvector service.
- The evidence-compliance and project studio frontends update Vite's
  development-server dependencies for a published advisory.

## 1.0.1 - 2026-10-06

Version 1.0.1 was never published to PyPI; its changes ship in 3.0.0.

Agloom 1.0.1 redesigns the public API around standard LangChain and LangGraph
contracts, adds policy-governed tools, and rebuilds Loop Engineering. Most
changes below require code changes; see the
[documentation](https://agloom.readthedocs.io/en/latest/) for the current API.

### Added

- `PolicyManager`: agentbarrier policies for every tool call. Ordered allow,
  deny, and approval rules with argument conditions, defined in Python, strict
  JSON files, or mappings; tools denied for every call are hidden from the
  model; `on_denied="raise"` or `"inform_model"`. Calls made from code with
  `execute_capability` are governed too, and their denials emit
  `ToolCallDenied`.
- Policies judge the arguments a tool actually receives: every call is
  validated against the tool's schema first (the tool's own Pydantic model,
  with its validators and defaults; strict JSON Schema validation, with
  top-level defaults, for MCP tools), so optional arguments the model omits
  reach rule conditions with their defaults. An invalid call is returned to
  the model, emits `ToolCallDenied` with reason `InvalidArguments`, and records
  no action; `execute_capability` raises `CapabilityResolutionError` instead.
- Consequential tools (`consequential={tool: idempotency_key}`) with approval
  binding, durable idempotency with at-most-once automatic execution, replay
  of recorded results, emergency
  pauses, action limits, and audit receipts, backed by a SQLite or PostgreSQL
  agentbarrier store. A consequential tool that raises fails closed: its
  outcome is recorded as unknown (with an `ActionFailed` event), and calls with
  the same key are refused until an operator reconciles the action in
  agentbarrier. A duplicate model call made while the action runs waits for it
  and replays its result; a duplicate direct call raises `ActionInProgress`.
- Durable approvals and reconciliations: with a checkpointer, a pending
  approval pauses the run (`APPROVAL_INTERRUPT`), and so does a consequential
  tool that raised (`RECONCILIATION_INTERRUPT`). After a reviewer decides, or
  an operator reconciles the action, in agentbarrier, `agent.resume(config)`
  continues: an approved call runs at most once, a not-committed call runs
  again once (after a fresh approval when its rule requires one), and a
  committed result is replayed to the model. Without a checkpointer, and for
  direct `execute_capability` and `PolicyManager.execute` calls,
  `ApprovalRequired` or `ActionOutcomeUnknown` is raised instead.
- `ExecutionLimits` for recursion depth, child count, parallel fan-out, plan
  length, handoffs, wall-clock time, and the topologies recursive children may
  select. One recursion budget covers the whole invocation, including every
  loop iteration.
- `middleware=`: LangChain `AgentMiddleware` applied to every tool-capable agent
  in every topology, to DIRECT answers, and to synthesized answers. Tools
  contributed by middleware are registered as capabilities (provider
  `middleware`): routed, shown to task analysis, governed by the policy, and
  declarable as consequential.
- `behavior_signals`, an `on_decision` hook that feeds BehaviorWeave decisions
  into Loop Engineering.
- `mcp=`: an application-owned `MCPRuntime` from mcp-capability-router
  (FastMCP, MCP 2.x) whose catalog is read on every request; MCP tools are
  named `<server_id>__<tool>`.
- `DefaultCapabilityRouter(capability_filter=, embeddings=, retriever=,
  reranker=, max_results=)` and the `CapabilityFilter` contract.
- Loop Engineering on the LangGraph functional API: checkpointed iterations,
  `ModelLoopEvaluator` and `LoopAssessment` (the default judge for
  multi-iteration policies), iteration context passed to the model as data,
  standing human feedback (from `agent.resume` or
  `feedback=FeedbackManager(...)`) applied to every later iteration, source
  refresh through `refresh=RefreshEngine(...)`, loop pauses (`LOOP_INTERRUPT`)
  resumed with feedback, `LoopPolicy.max_context_chars`, and the
  `behavior_intervention` termination reason.
- `Agent.resume` and `Agent.aresume` continue approvals, breakpoints
  (`BREAKPOINT_INTERRUPT`), loop pauses, and runs interrupted by a crash or
  cancellation from the last checkpoint, without repeating completed steps;
  `invoke(None, config)` and `invoke_loop(None, config)` also continue a
  checkpointed thread. A resumed run keeps the plan it paused in, with the
  same capabilities and topology at every recursion depth.
- `Agent.invoke_loop` and `Agent.ainvoke_loop` return a `LoopResult` with the
  answer, the typed loop state, pending interrupts, and the error.
- `Agent.with_structured_output(schema, **options)` validates answers with
  xstructured for any execution mode and accepts text, messages, or mappings.
- Streaming: `stream_mode="messages"` and `"custom"` include nested topology
  graphs; internal decisions are never streamed as tokens.
- Policy and loop events (`ToolCallDenied`, `ApprovalRequired`,
  `ActionExecuted`, `ActionReplayed`, `ActionFailed`, `LoopRefreshed`) and the
  Prometheus metric `policy_actions_total{tool,outcome}`;
  `PrometheusObserver.start_http_server()` and `server_port`.
- Errors: `ExecutionPaused`, `PolicyViolationError`,
  `PolicyConfigurationError`, and `HarnessError`.
- Support for Python 3.13 and 3.14, and the `agloom[postgres]` and
  `agloom[sqlite]` extras.
- Release artifacts built in CI with a CycloneDX SBOM and build provenance
  attestations, published with PyPI trusted publishing.

### Changed

- `recursion=True, recursion_policy=RecursionPolicy(...)` became
  `limits=ExecutionLimits(...)`; `max_subtasks` is now `max_children`, and
  `max_depth=0` disables recursion.
- `ExecutionLimits.max_workers` bounds Planner waves and Blackboard
  contributors. A `max_concurrency` in the run configuration limits only how
  many inputs `batch` runs at once.
- `create_agent` rejects policy-governed tools whose arguments the policy cannot
  judge: schemas other than a Pydantic v2 model or a JSON schema, arguments
  with no JSON form, and tools without an `args_schema` whose `_run` takes
  `*args`, `**kwargs`, or a `RunnableConfig` (such as a plain single-input
  `Tool`); and string idempotency keys that do not name an argument that can
  be a string.
- `capability_policy=` (`CapabilityPolicy.allows`) became
  `capability_router=DefaultCapabilityRouter(capability_filter=...)` with
  `CapabilityFilter.allows(task, capability)`.
- Capability routing is enforced at execution time: a call to an agent tool
  that was not offered for the request is answered with an error tool message
  and a `ToolCallDenied` event with reason `ToolNotOffered`.
- `capability_embeddings`, `capability_retriever`, `capability_reranker`, and
  `max_selected_capabilities` moved to `DefaultCapabilityRouter(embeddings=,
  retriever=, reranker=, max_results=)`.
- `context_options` became ContextSage `IntelligentSummarizationMiddleware` in
  `middleware=`.
- `behavior_options` became BehaviorWeave `BehaviorWeaveMiddleware` in
  `middleware=`, with `on_decision=agloom.behavior_signals`.
- `feedback_options` became `feedback=FeedbackManager(...)`.
- `refresh_source`, `refresh_operation`, and `refresh_options` became
  `refresh=RefreshEngine(source, operation)`; the loop refreshes only with
  `LoopPolicy(allow_refresh=True)`.
- Explainability is opt-in: `xai_options` and `xai_enabled` became
  `explainability=XAIRuntime(...)`.
- `structured_output_schema` and `agent.structured_output` became
  `agent.with_structured_output(schema)`.
- MCP moved from `mcp_client`, `mcp_server_name`, and related parameters
  (langchain-mcp-adapters) to `mcp=MCPRuntime`. Register servers with
  `register_mcp(server_id, target, refresh=RefreshPolicy(on_register=True))`
  (or call `await runtime.refresh()`) so that their capabilities are
  discovered.
- `event_sink=` became `observers=[callable]`.
- `RuntimeError` and `RecursionError` became `HarnessError` and
  `RecursionLimitError`.
- `invoke` and `ainvoke` raise `ExecutionPaused` when a run pauses.
- A checkpointer requires a `checkpoint_authorizer`; `interrupt_before` and
  `interrupt_after` require a checkpointer and an explicit single `pattern`,
  and recursive children never stop at them; `LoopPolicy(allow_topology_change=True)`
  requires automatic selection or an allow-list.
- An invalid Planner plan gets one correction round with the validation error
  before the run fails.
- Input messages may contain only user and assistant turns; trusted
  instructions belong in `system_prompt`.
- Requests that ask for actions no available tool can perform no longer fail:
  the execution is told which actions are unavailable and answers what cannot
  be done, and the `TopologySelected` event reports how many were missing.
- `LoopPolicy.max_retries` alone bounds retries after failed iterations; it
  replaces `max_failures`.
- Agents configured with `mcp=`, `refresh=`, or `feedback=` use the async API.
- Python 3.12 or later; LangChain 1.4, LangGraph 1.2, and all integrations
  upgraded to their current releases.

### Removed

- The durable runtime (`agloom.runtime.durable`, including `DurableWorker`,
  `InMemoryDurableStore`, `RunControl`, `CheckpointTakeoverPolicy`,
  `verify_durable_store`, and `ResumeMode`). Use a LangGraph checkpointer with
  `agent.resume(config)`, consequential tools for idempotent side effects,
  and your application's job queue for background execution.
- `RuntimeController` (call `agent.stop()` on each agent), `Lifecycle`, and
  `LifecycleState` (observe events instead).
- `Loop` and `LoopExecution`; every invocation runs Loop Engineering through
  the agent, and `invoke_loop` returns the loop state.
- The capability providers (`CapabilityProvider`, `LocalLangChainToolProvider`,
  `ApplicationCapabilityProvider`, `MCPCapabilityProvider`, and
  `MCPRemoteCapability`); capabilities come from `tools=`, `capabilities=`,
  `middleware=`, and `mcp=`.
- `LifecycleError`, `LoopConfigurationError`, `LoopPolicyError`,
  `LoopIterationLimitError`, `LoopTimeoutError`, `LoopStagnationError`, and
  `LoopOscillationError`. Iteration and duration budgets, stagnation, and
  oscillation end a loop with a termination reason, and an invalid
  `LoopPolicy` raises Pydantic's `ValidationError`.
- `application_observers`, `observability_enabled`, and
  `observability_status`.
- `CallableObserver` and `CompositeObserver` from the public API; pass
  callables in `observers=` directly.
- `LoopPolicy(max_failures=...)` and `allow_delegation`.
- The `*_options` parameters, `context_model`, and the `mcp_*` parameters of
  `create_agent`.
- The `langchain-mcp-adapters` dependency.
- The `langchain-openai` dependency; install the LangChain integration for
  your model provider.

### Fixed

- Agents no longer set `name` on assistant messages, which several
  OpenAI-compatible providers reject; agent names are kept as LangChain
  metadata.
- Checkpoints contain only JSON-compatible values and LangChain messages, so
  agents run with `LANGGRAPH_STRICT_MSGPACK=true`.
- An agent that pauses inside another graph, or whose run LangGraph drains,
  reports `ExecutionPaused` instead of `ExecutionFailed`, and a stream consumer
  that stops early or an `asyncio` cancellation (a timeout or a client
  disconnect) reports `ExecutionCancelled`.

## [1.0.0] - 2026-09-27

Initial release of the Agloom agent harness: `create_agent` with automatic,
constrained, or explicit selection between DIRECT execution and eight
topologies; capability routing across LangChain tools, application services,
and MCP; bounded recursion; Loop Engineering; checkpointing, human-in-the-loop,
and streaming; and observers for structured logs, Prometheus, and Langfuse.

[Unreleased]: https://github.com/smuniharish/agloom/commits/master
[1.0.0]: https://pypi.org/project/agloom/1.0.0/
