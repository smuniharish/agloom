# Long-Running Project Engineering Studio

A full-stack reference application for long-running, governed agent work built
on **Agloom Loop Engineering**. One FastAPI API, one durable procrastinate
worker, one PostgreSQL database, and one React UI serve two areas:

- **Product Studio** (`/api/product`, UI tab *Product Studio*): an agent builds
  a React/FastAPI product in a private run workspace. Completion is decided by
  objective filesystem, allowlisted-command, and browser evidence, and
  publishing the release is a human-approved action that runs at most once.
- **Evidence Lab** (`/api/evidence`, UI tab *Evidence Lab*): an agent
  researches revisioned vendor security and compliance records, inspects a
  live trust page, writes cited claims, rejects bad citations, replans
  coverage gaps, refreshes changed evidence, and holds every validated result
  for a reviewer before publishing it.

## Architecture

```mermaid
flowchart TB
    UI["React UI (two tabs)"] -- "OIDC + PKCE (Keycloak)" --> API["FastAPI API<br/>/api/health, /api/ready"]
    API --> PR["/api/product<br/>(backend/product)"]
    API --> EV["/api/evidence<br/>(backend/evidence)"]
    API -- "admission: run row + job in one transaction<br/>SSE from the persisted run event logs" --> DB[("PostgreSQL 18 + pgvector<br/>both areas' tables (one Alembic chain)<br/>procrastinate queue, LangGraph checkpoints<br/>agentbarrier actions, approvals, audit")]
    DB --> W["procrastinate worker(s)<br/>queues studio-runs and evidence"]
    W --> PA["Product agent: ReAct + LoopPolicy"]
    PA --> PT["Workspace tools, Playwright MCP (preview only)"]
    PT --> VX["Isolated validation-executor<br/>(allowlisted checks, no credentials)"]
    W --> EA["Evidence agent: ReAct + LoopPolicy"]
    EA --> ET["Filesystem/Everything MCP, RefreshEngine"]
    ET --> BR["Isolated browser service<br/>through an authenticated MCP bridge"]
    W --> M["Ollama all-minilm embeddings, EXPLABS_* chat model,<br/>OTLP + Langfuse observers"]
```

Shared infrastructure lives in `backend/`: `config.py`, `auth.py` (OIDC and
tenant scope), `db.py` (connection pools, schema checks), `jobs.py` (one
procrastinate app), `migrate.py`, `observability.py`, `streaming.py` (SSE),
`app.py` (API), and `worker.py`. Each area is a package with its own agent,
governance policy, store, MCP setup, and router.

## Capabilities

**Product Studio**

- Projects seeded from the `Pulseboard` specification (`seed/product_spec.json`,
  four measurable criteria), tasks, runs, run evidence, and semantic artifact
  search over released files.
- Agent: `create_agent(AgentConfig(...))`, ReAct topology, `LoopPolicy`
  (5 iterations, 30 minutes, 80 tool calls), ContextSage summarization, a
  model-call limit, and `ValidationLoopObserver`. An iteration completes only
  when every criterion passes and the run published exactly the validated
  files.
- Tools pass through an agentbarrier policy: workspace read/write (`.agloom`
  is read-only), `run_allowlisted_check` (`frontend-build`, `frontend-test`,
  `backend-test`, run by the `validation-executor`), `validate_preview` and
  Playwright MCP navigation/snapshots restricted to `TARGET_PREVIEW_URL`;
  `publish_release` requires approval. Everything else is denied.
- Ambiguous releases wait in `awaiting_reconciliation` until an operator
  reconciles them through the UI or API.
- Release inventory: every file in the run workspace except the top-level
  `.agloom` directory is part of the release. Writes accept only UTF-8 text
  files of supported release types up to 256,000 bytes, outside `.agloom` and
  generated directories, and never follow links. Links, junctions, special
  files, binary or non-UTF-8 content, unsupported file types, files over
  256,000 bytes, more than 500 files, non-portable names (reserved device
  names, `<>:"|?*\`, control characters, trailing dots/spaces), nested or
  case-variant `.agloom` directories, and generated directories
  (`.git`, `.venv`, `node_modules`, ...) are never skipped silently: the release
  gate refuses and names each offending file. The fingerprint is a SHA-256 over
  the sorted, normalized `path + content hash` pairs, so additions, changes,
  and deletions all change it.
- Approval is bound to the exact candidate fingerprint: changing any file
  after approval, or rebasing, requires a new approval.
- Publication re-inventories the run under the project lock and refuses
  unless it still matches the approved fingerprint, copies exactly those files
  to a staging directory, re-checks each file's hash, fsyncs, then swaps it in
  with renames while the previous version is kept as a backup until the swap
  is synced where supported. If the swap or sync reports a failure, the
  previous release is restored; an interrupted publication is recovered on the next
  open/publish. A per-project lock (Postgres advisory lock, shared by every
  worker) serializes publications.
- Stale releases: each run records the fingerprint of the active release it
  started from. If another run published since, publication is refused with a
  recorded `publication_conflict` instead of overwriting the newer release.
  The agent's `rebase_workspace` tool merges the newer release's changes into
  the run (refusing, and changing nothing, when both changed a file
  differently); the rebased candidate is validated and approved again before
  it can publish. Re-publishing the same fingerprint is a no-op, and
  `publish_release` re-validates every criterion against the exact
  fingerprint it publishes.
- Acceptance criteria are validated on input: file/content targets are
  normalized workspace paths outside `.agloom`, command targets are allowlisted
  checks, and browser targets are http(s) URLs.

**Evidence Lab**

- Runs in *Loop Engineering* or *one-shot baseline* mode, with deterministic
  citation precision, coverage, and quality metrics and a per-iteration
  timeline (`EvidenceLoopObserver`).
- `RefreshEngine` re-indexes `data/sources.json` revisions into pgvector,
  comparing the complete set of sources so added, changed, and deleted
  sources are all detected; deleted sources are removed from the index. A
  failed refresh is redone on retry, and repeating a refresh changes nothing.
  The publication gate holds stale drafts back.
- Published evidence is immutable: each citation is bound to a
  content-addressed snapshot of the exact source (id, revision, URI, SHA-256,
  and body, stored once per tenant and protected against updates and
  deletes), so later edits or deletions of a source never change a published
  run.
- MCP: Filesystem (`workspace/evidence`), Everything, and Playwright in the
  isolated `browser` container, reached through a token-authenticated bridge
  that hides the unsafe code tool; Chromium traffic goes through an egress
  proxy that only reaches public addresses (IPv4 embedded in IPv6 mapped,
  6to4, Teredo, and NAT64 addresses is checked too) on ports 80/443 and the
  pinned `target-site`. It forwards one request per connection, rebuilds the
  `Host` header from the checked target, and refuses chunked or ambiguous
  request framing.
- `publish_evidence` requires approval (7-day window) and publishes once per
  run; the governance view (`GET /api/evidence/governance`) shows the policy.

Both areas authenticate every `/api` request except health/readiness with OIDC
(`iss`, `aud`, `exp`, `sub`, `tenant_id`; asymmetric algorithms only). Rows,
events, idempotency keys, checkpoint threads, and agentbarrier actions are
scoped to the tenant, and IDs from another tenant return 404.
`REQUIRE_SEPARATE_APPROVER=true` forbids reviewing your own runs.

## Durability guarantees

- **Durable submission**: the run row and its procrastinate job commit in one
  transaction. An `Idempotency-Key` header returns the existing run, and a task
  (Product) has at most one active run.
- **No duplicate execution**: jobs of a run share a procrastinate lock and a
  queueing lock, so one run never executes twice at the same time.
- **Checkpoints**: `AsyncPostgresSaver`; the thread is the run ID, admitted
  only for the owning tenant. Retried jobs continue from the last checkpoint,
  so completed iterations, model calls, and tool calls are not repeated.
- **Crash and stalled-job recovery**: workers send heartbeats; periodic jobs
  (`studio.recover_stalled_runs`, `recover-stalled-evidence-jobs`) requeue the
  jobs of dead workers (`EVIDENCE_STALLED_JOB_SECONDS` for Evidence). A stall
  counts as an attempt: once the retry budget is spent the job and run are
  marked failed instead of being requeued forever. Resuming a paused run
  reuses a job that is already queued for it.
- **Retries**: transient database, network, and provider failures retry with
  exponential backoff (5 attempts for Product, `EVIDENCE_JOB_MAX_ATTEMPTS` for
  Evidence) before a run is marked failed.
- **Human approval and resume**: consequential actions pause the run; an
  approval queues a resume job and the approved action runs at most once
  (agentbarrier replays a stored result after a crash, and the publication
  itself is idempotent per run). Rejection ends the run.
- **Cancellation**: cancels a queued job, aborts a running one cooperatively
  with `Agent.stop()` at the next model or tool boundary, or withdraws a
  pending approval.
- **Graceful shutdown**: on SIGTERM a worker waits `WORKER_SHUTDOWN_TIMEOUT`
  seconds, then stops in-flight runs; they resume from their checkpoints.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | liveness (public) |
| GET | `/api/ready` | 503 while PostgreSQL, the queue, or an area store is unavailable (public) |
| GET, POST | `/api/product/projects` | list or create projects |
| GET | `/api/product/projects/{id}` | project with tasks |
| POST | `/api/product/projects/{id}/tasks` | create a task |
| POST | `/api/product/tasks/{id}/run` | admit a run (`202`, `Idempotency-Key`) |
| GET | `/api/product/runs/{id}` | run |
| GET | `/api/product/runs/{id}/events` | SSE events (`Last-Event-ID` resumes) |
| GET | `/api/product/runs/{id}/evidence` | validation evidence |
| POST | `/api/product/runs/{id}/cancel` | cancel |
| GET | `/api/product/runs/{id}/approvals` | pending approvals |
| POST | `/api/product/runs/{id}/approvals/{action_id}` | approve or reject |
| POST | `/api/product/runs/{id}/reconciliations/{action_id}` | reconcile an ambiguous release |
| GET | `/api/product/projects/{id}/artifacts/search?q=` | semantic artifact search |
| GET | `/api/evidence/governance` | policy and loop settings |
| POST | `/api/evidence/runs` | admit a run (`202`, `Idempotency-Key`) |
| GET | `/api/evidence/runs/{id}` | run, timeline, metrics, approval |
| GET | `/api/evidence/runs/{id}/events` | SSE events (`Last-Event-ID` resumes) |
| POST | `/api/evidence/runs/{id}/cancel` | cancel |
| POST | `/api/evidence/runs/{id}/decision` | approve or reject the publication |

Disconnecting from either event stream does not cancel the run. Reconnect
with `Last-Event-ID` to continue reading from the persisted event log. Replays
load events in bounded pages rather than loading the entire backlog at once.
When Evidence Lab reloads, it checks the current run before stopping at a
replayed approval. A previous approval remains visible in the event history
without reopening a review or replacing a published result.

The `validation-executor` service exposes `GET /health` and `POST /execute`
on the internal sandbox network only. Each frontend check runs a build or
test after preparing the dependencies; setup alone is not a validation result.

## Run with containers

```powershell
Set-Location examples\project_engineering_studio
Copy-Item .env.example .env
# Set EXPLABS_API_KEY, POSTGRES_PASSWORD, BROWSER_BRIDGE_TOKEN, and the Keycloak values.
podman compose --env-file ..\..\.env -f ..\observability\compose.yaml up -d   # shared observability network
podman compose up --build
```

`docker compose` accepts the same arguments. Compose starts Keycloak and
provisions the realm, runs `migrate` (`python -m backend.migrate`), then starts
the API, the worker, the validation executor, the browser service, the target
sites, and the UI. Open <http://localhost:5182>; the API is on
<http://localhost:8010/docs> and PostgreSQL on `127.0.0.1:55442`. Inside the
containers the model gateway defaults to
`http://host.containers.internal:4000/v1`. Scale workers with
`podman compose up --scale worker=3`.

The API, worker, validation executor, and browser run as non-root users with
read-only root filesystems and `no-new-privileges`. These services drop all
Linux capabilities except `SYS_CHROOT` for the browser's Chromium sandbox.
The browser receives its bridge token, not model or database credentials.
It shares a control network with the worker and an egress network with
`target-site`. These restrictions do not apply to every supporting service;
for example, the Compose stack uses Keycloak's development mode.

## Run locally

Use Node.js 24 for the frontend and the local MCP servers.

```powershell
uv sync --python 3.14
$env:DATABASE_URL = "postgresql://studio:<password>@127.0.0.1:55442/studio"
uv run python -m backend.migrate
uv run uvicorn backend.app:app_factory --factory --port 8010   # add --loop asyncio:SelectorEventLoop on Windows
uv run python -m backend.worker                                # second terminal
Set-Location frontend; npm ci; npm run dev                     # http://localhost:5182
```

Set `WORKER_IN_API=true` to run the worker inside the API process.
`PRODUCT_BROWSER_VALIDATION=false` disables the Product Playwright MCP server;
`PLAYWRIGHT_BROWSER=msedge` uses an installed browser. Evidence's browser is
registered only when `BROWSER_BRIDGE_TOKEN` is set. See `.env.example` for all
settings and [MIGRATIONS.md](MIGRATIONS.md) for the schema.

## Observability

With `OBSERVABILITY_ENABLED=true` the API and worker emit structured event
logs and OpenTelemetry spans and metrics over OTLP gRPC to
`OTEL_EXPORTER_OTLP_ENDPOINT` (service `project-engineering-studio`,
instance `<hostname>/api` or `<hostname>/worker`), and Langfuse traces when
both Langfuse keys are set. Besides Agloom's execution, policy, and loop
instruments the app reports `project_engineering_studio.jobs{status}`,
`project_engineering_studio.queue.oldest_job_age`,
`project_engineering_studio.evidence.runs{status}`,
`project_engineering_studio.evidence.decisions{decision}`, and the
`project_engineering_studio.evidence.quality` gauge. In Compose the API and
worker join `agloom-observability_default` as `project-engineering-studio-api`
and `project-engineering-studio-worker`.

## Tests

```powershell
uv sync --python 3.14
uv run pytest -q                       # offline unit and API tests (default)
$env:TEST_DATABASE_URL = "postgresql://postgres:<password>@127.0.0.1:5432/postgres"
uv run pytest -q -m postgres           # migrations, queue, checkpoints, agentbarrier on PostgreSQL
$env:EVIDENCE_LIVE_TESTS = "1"          # plus DATABASE_URL, OLLAMA_URL, EXPLABS_*
uv run pytest -q -m live               # real model, MCP servers, embeddings, PostgreSQL
Set-Location frontend; npm ci; npm run build
```

Default tests use scripted chat models, procrastinate's in-memory connector,
in-memory checkpointers, SQLite agentbarrier stores, and in-process MCP
servers. On Windows without long-path support, keep the projects root and any
custom pytest `--basetemp` path short: run workspaces add two UUID directories
before the generated files.

`postgres` tests create a private database on `TEST_DATABASE_URL`
(a role that may create databases) and drop it afterwards; without it they
start a throwaway `pgvector/pgvector:pg18` container through testcontainers.

## Consolidated from

| Original | New location |
| --- | --- |
| `examples/autonomous_product_studio/backend/*` | `backend/product/*`; shared parts in `backend/{config,auth,db,jobs,migrate,observability,streaming,app,worker}.py` |
| `examples/autonomous_product_studio` `/api/*` routes | `/api/product/*` |
| `examples/autonomous_product_studio/frontend` | `frontend/src/product/` (tab *Product Studio*) |
| `examples/autonomous_product_studio/tests` | `tests/product/` |
| `examples/autonomous_product_studio/target`, `seed` | `target/preview/`, `seed/` |
| `examples/continuous_evidence_lab/backend/*` | `backend/evidence/*`; `setup_database` in `backend/migrate.py` |
| `examples/continuous_evidence_lab` `/api/*` routes | `/api/evidence/*` |
| `examples/continuous_evidence_lab/frontend` | `frontend/src/evidence/` (tab *Evidence Lab*) |
| `examples/continuous_evidence_lab/browser-service`, `browser.Containerfile`, `browser-chromium.sh` | `browser-service/` (`Containerfile`, `chromium.sh`) |
| `examples/continuous_evidence_lab/tests` | `tests/evidence/` |
| `examples/continuous_evidence_lab/data`, `target`, `workspace` | `data/`, `target/site/`, `workspace/evidence/` |
| Both Alembic chains | one baseline revision, [MIGRATIONS.md](MIGRATIONS.md) |
| Both `compose.yaml` files | `compose.yaml` |
