# Engineering Evidence and Compliance

A FastAPI and React application with two evidence-driven review workflows. Both
use an Agloom agent that must ground its answer in retrieved evidence. Both
publish their result to a register under an agentbarrier policy, where
consequential actions wait for a human reviewer and every result is recorded
once: agentbarrier runs each publication at most once and the register write
is idempotent.

| Area | UI tab | API prefix | Purpose |
|---|---|---|---|
| Compliance audits | `#compliance` | `/api/compliance` | Audits a public URL against approved web policies and records the verdict in a compliance register. |
| Change investigations | `#changes` | `/api/changes` | Decides whether a release is ready to deploy and publishes the go/no-go decision to a release register. |

This is a demo, not legal or release advice. The policies in
`data/policies.json` and the documents in `workspace/changes/` are fictional.
A published verdict records a decision against those configured policies;
it does not establish regulatory compliance.

## Architecture

```text
React UI ──/api──▶ FastAPI ─┬─ /api/compliance ─▶ Auditor
                            │     ├─ policy index (pgvector, Ollama all-minilm)
                            │     ├─ MCPRuntime: Playwright · filesystem · everything
                            │     ├─ Agloom agent (ReAct) ─▶ OpenAI-compatible model
                            │     └─ PolicyManager (agentbarrier) ─▶ compliance register
                            ├─ /api/changes ────▶ Investigator
                            │     ├─ evidence index (pgvector, Ollama all-minilm)
                            │     ├─ MCPRuntime: filesystem · everything · Playwright
                            │     ├─ Agloom agent (ReAct) ─▶ OpenAI-compatible model
                            │     └─ PolicyManager (agentbarrier) ─▶ release register
                            └─ /api/health (both areas)
```

The FastAPI lifespan (`backend/runtime.py`) starts both areas on one PostgreSQL
pool, one Ollama embedding client, and one telemetry setup. It stops them in
reverse order.

The two areas share these modules:

- `backend/settings.py`: configuration.
- `backend/observability.py`: observers and OpenTelemetry.
- `backend/mcp_launch.py`: MCP server launch specs.
- `backend/common.py`: model factory and helpers.
- `backend/stores.py`: PostgreSQL and in-memory stores and the feedback store.
- `backend/api.py`: response bodies both areas' routers share.

Each area keeps its own agent, governance, MCP servers, and tables. The two
areas never share state.

### Compliance audits (`backend/compliance/`)

| Component | Role |
|---|---|
| `create_agent(AgentConfig(..., topology=TopologyConfig(pattern="react")))` | Writes the audit. The agent may search the policies with the local `search_policies` tool. |
| `agent.with_structured_output(StructuredOutputConfig(parser=ParserRequest(target=AuditReport), repair=model))` | Parses and validates the `AuditReport`, with one repair attempt (xstructured). |
| `MCPRuntime` | Runs the Playwright, filesystem, and Everything stdio servers (`compliance-*`), with at most 3 concurrent operations and a 30 s timeout. The servers are discovered at registration. |
| `DefaultCapabilityRouter` with a local-tools filter | Gives the model no browsing or file tools, because audited pages are untrusted. The application collects that evidence itself. |
| `IntelligentSummarizationMiddleware` (contextsage) | Summarizes conversations above 100k tokens and keeps the last 8 messages. |
| `BehaviorWeaveMiddleware` + `behavior_signals` | Stops repeated identical policy searches and turns these decisions into Loop Engineering signals. |
| `PolicyManager` | Applies the agentbarrier policy to every tool call and to recording audits. |
| `RefreshEngine` | Keeps the policy index in sync with `data/policies.json`, applying edits and removals incrementally. |
| `FeedbackManager` | Stores reviewer ratings and corrections. |

Audit flow:

1. Retrieve the closest policies from pgvector, optionally limited to
   `policy_ids`. Findings may cite only these IDs.
2. Collect MCP evidence through `Agent.aexecute_capability`:
   - a filesystem check;
   - an Everything echo, resource, and prompt check;
   - a Playwright navigation and accessibility snapshot of the URL.

   Before the browser opens the URL, the outbound URL policy checks it and
   follows its redirects hop by hop (see [Outbound requests](#outbound-requests));
   a refused URL or redirect is answered with HTTP 403. If the page is
   unreachable, it is reported as unavailable and the model is told to answer
   `needs_review`.
3. Ask the agent for the audit, passing the snapshot as untrusted data. An
   ungrounded report gets one correction round and is otherwise rejected with
   HTTP 502.
4. Record the verdict with the consequential `record_audit` capability. The
   idempotency key is the audit ID.

The bundled `target/compliance/` page collects an email address over HTTP with
no privacy notice, so it fails the transport and privacy policies.

### Change investigations (`backend/changes/`)

| Component | Role |
|---|---|
| `create_agent(AgentConfig(..., topology=TopologyConfig(pattern="react")))` | Investigates with the local `semantic_change_search` tool and the read-only filesystem MCP tools, then answers with an `InvestigationReport`. |
| `agent.with_structured_output(StructuredOutputConfig(parser=ParserRequest(target=InvestigationReport), repair=model))` | Parses and validates the report, with one repair attempt. |
| `MCPRuntime` | Runs the filesystem, Everything, and Playwright stdio servers (`changes-*`), with a PostgreSQL capability registry, 6 concurrent operations, and a 60 s timeout. |
| `DefaultCapabilityRouter` | Offers only local and filesystem MCP tools, ranked with Ollama embeddings, the pgvector retriever, and a term-overlap reranker. |
| `IntelligentSummarizationMiddleware` (contextsage) | Summarizes conversations above 16k tokens and keeps the last 12 messages. |
| `BehaviorWeaveMiddleware` + `behavior_signals` | Stops repeated identical tool calls. The state is stored in PostgreSQL. |
| `ModelCallLimitMiddleware` | Allows at most 8 model calls per run. |
| `PolicyManager` | Applies the agentbarrier policy to every tool call and to publishing decisions. Denied model tool calls are returned to the model as errors. |
| `RefreshEngine` | Keeps the evidence index in sync with `workspace/changes/`, so restarts re-index only what changed. |
| `FeedbackManager` | Stores reviewer feedback on an investigation thread. |
| `XAIRuntime` (agxai) | Stores run provenance (explainability) in PostgreSQL. |

Investigation flow:

1. Retrieve the closest `ADR-*`, `RELEASE-*`, and `RUNBOOK-*` documents. Only
   their IDs may be cited.
2. Collect MCP evidence:
   - the workspace listing;
   - an Everything echo, resource, and prompt check;
   - a Playwright snapshot of the release status page (`TARGET_SITE_URL`).
3. Ask the agent for the report. Every claim must cite exactly one allowed ID.
   An ungrounded report gets one correction round and is otherwise rejected
   with HTTP 502.
4. Publish the decision with the consequential `record_release_decision`
   capability. The idempotency key is the investigation ID.

The seeded workspace yields a high-risk no-go. Release 4.9 lowers the checkout
pool to 16 connections, below the 40-connection minimum in ADR-101, and the
load test and database approval are missing.

## Policies

agentbarrier evaluates the rules in order and the first match wins. Everything
not matched is denied.

Compliance policy (`backend/compliance/governance.py`, version
`web-compliance-2026-10`):

| Effect | Tool | Condition |
|---|---|---|
| require approval | `record_audit` | `verdict == "pass"` (compliance officer, 24 h) |
| allow | `record_audit` | `verdict` is `fail` or `needs_review` |
| deny | `compliance-playwright__*` | A `filename` argument is present. |
| deny | `compliance-playwright__browser_navigate` | `url` starts with `http://169.254.169.254`. |
| allow | `compliance-playwright__browser_navigate` | `url` starts with `http://` or `https://`. |

These URL prefix rules are defence in depth only. The outbound URL policy and
the egress proxy below are what stop requests to internal destinations.
| allow | `compliance-playwright__browser_snapshot`, `search_policies`, `compliance-filesystem__list_allowed_directories` | |
| allow | `compliance-everything__echo`, the architecture resource, `simple-prompt` | |

If the policy refuses a URL, the API answers with HTTP 403.

### Outbound requests

Both areas' browsers (Playwright MCP) are started with `--proxy-server` pointing
at an egress proxy that the backend runs on `127.0.0.1` (`backend/egress.py`).
Every request the browser makes (navigations, redirects, subresources, and
`CONNECT` tunnels for HTTPS) goes through it, and the proxy applies one URL
policy to each:

- only `http` and `https`, parsed with a URL parser; URLs with user info are refused;
- only ports in `EGRESS_ALLOWED_PORTS` (default `80,443`);
- host names are resolved and **every** address must be public unicast. Every
  block in the IANA IPv4 and IPv6 special-purpose address registries is
  refused: loopback, private (RFC 1918), CGNAT `100.64.0.0/10`, link-local
  (including `169.254.169.254` and `fd00:ec2::254`), unique-local `fc00::/7`,
  documentation and benchmarking ranges, IPv4-mapped, 6to4, Teredo, and SRv6
  addresses, and the rest of the registry; multicast and the deprecated
  IPv4-compatible and site-local blocks are refused as well. A NAT64 address
  (`64:ff9b::/96`) is judged by the IPv4 address it embeds. Alternate IPv4
  spellings (`2130706433`, `0177.0.0.1`, `0x7f.1`, `127.1`), bracketed IPv6,
  and trailing dots are normalized first;
- the proxy resolves the name again when it connects and connects only to the
  address it just checked, so DNS rebinding cannot swap in an internal address;
- the proxy accepts only unambiguous HTTP/1.x framing: one Content-Length
  (repeats must be identical), no Transfer-Encoding (`501`), bodies up to
  10 MiB (`413`), and strictly formed request lines and header fields. Anything
  else is answered with `400` before any upstream connection is opened, and the
  site receives a single Content-Length the proxy verified;
- before navigation, the compliance auditor follows the audited URL's redirects
  hop by hop (at most `EGRESS_MAX_REDIRECTS`, default 5) through the same proxy.
  This sends one extra `GET` to the audited site.

Refused requests get HTTP 403 with `X-Egress-Policy: blocked`; the browser sees
them as failed loads. `EGRESS_INTERNAL_HOSTS` is the explicit list of internal
hosts (`host` or `host:port`) the browsers may reach anyway; compose sets it to
`target-site`. Listing a host widens the policy for that host only, and only to
private-use (RFC 1918), unique-local, and loopback addresses, which covers
Docker and Podman networks. Every other non-public address stays refused for
it, including cloud metadata, link-local, CGNAT, documentation, and NAT64 or
6to4 addresses that embed one of them; an entry that is itself such an address
is a configuration error. `TARGET_SITE_URL` must itself pass the policy.

WebRTC cannot route around the proxy: each browser start gets a fresh profile
whose `webrtc.ip_handling_policy` preference is `disable_non_proxied_udp`, and
the launch also passes `--force-webrtc-ip-handling-policy=disable_non_proxied_udp`
(Chrome, Edge, and Chromium read the preference; Chromium's headless shell reads
only the switch). WebRTC then gathers no UDP candidates and can reach peers
only over TCP through the proxy, where the same policy applies.

Changes policy (`backend/changes/governance.py`, version
`engineering-change-2026-10`):

| Effect | Tool | Condition |
|---|---|---|
| require approval | `record_release_decision` | `decision == "go"` (release manager, 24 h) |
| allow | `record_release_decision` | `decision == "no_go"` |
| deny | `changes-playwright__*` | A `filename` argument is present. |
| allow | `changes-playwright__browser_navigate` | `url` starts with `TARGET_SITE_URL/`. |
| allow | `changes-playwright__browser_snapshot`, `semantic_change_search` | |
| allow | `changes-filesystem__` read, list, search, info, and tree tools | |
| allow | `changes-everything__echo`, the architecture resource, `simple-prompt` | |

### Record states

| State | Meaning |
|---|---|
| `recorded` | Written to the register. A repeated call replays the stored receipt. |
| `awaiting_approval` | A passing audit or a go decision is waiting for a reviewer. |
| `rejected` / `expired` | The reviewer rejected it, or the approval window closed. |
| `outcome_unknown` | The register write failed after it started. agentbarrier fails closed and never retries automatically. |

To resolve an `outcome_unknown` action:

1. Gather evidence from the register and reconcile the action:

   ```powershell
   uv run --frozen agentbarrier approvals reconcile --postgres-dsn-env DATABASE_URL `
     --outcome not_committed --resolved-by "<operator>" --reason "<evidence>" <action_id>
   ```

   Use `--outcome committed --result-json '{"recorded_at": "..."}'` instead if
   the row was written. Recording then replays that receipt without writing
   again.
2. Record the result:
   - compliance: `POST /api/compliance/audits/{id}/record` (UI button "Record
     after reconciliation");
   - changes: `POST /api/changes/investigations/{id}/publication` (UI button
     "Publish after reconciliation").

   These endpoints answer 409 while the action is still unknown.

With Compose, run the CLI inside the backend container:
`podman compose exec backend agentbarrier approvals reconcile ...`.

## API

Except for the health endpoints, every endpoint needs
`Authorization: Bearer <token>` and one of the listed roles. A missing or unknown
token gets 401; a missing role gets 403.

| Method | Path | Roles | Purpose |
|---|---|---|---|
| `GET` | `/api/health` | public | Status of both areas: runtime, table counts, MCP servers, telemetry. |
| `GET` | `/api/compliance/health` | public | Compliance area health. |
| `GET` | `/api/compliance/capabilities` | auditor, compliance officer | MCP server health and discovered capabilities. |
| `GET` | `/api/compliance/governance` | auditor, compliance officer | Policy rules and consequential actions. |
| `POST` | `/api/compliance/audits` | auditor | Send `{"url": ..., "policy_ids": [...]}`; returns the audit with its report and record state. |
| `GET` | `/api/compliance/audits/{id}` | auditor, compliance officer | Returns a stored audit of your tenant. |
| `POST` | `/api/compliance/audits/{id}/approval` | compliance officer | Send `{"approve": true, "reason": ...}` to decide a pending passing audit. |
| `POST` | `/api/compliance/audits/{id}/record` | compliance officer | Records an `outcome_unknown` audit after reconciliation. |
| `POST` | `/api/compliance/audits/{id}/feedback` | auditor, compliance officer | Send `{"rating": "up" \| "down", "correction": ...}`. |
| `POST` | `/api/compliance/policies/refresh` | compliance officer | Re-indexes changed policies. |
| `GET` | `/api/changes/health` | public | Changes area health. |
| `GET` | `/api/changes/capabilities` | investigator, release manager | MCP server health and discovered capabilities. |
| `GET` | `/api/changes/governance` | investigator, release manager | Policy rules and consequential actions. |
| `POST` | `/api/changes/investigate` | investigator | Send `{"question": ...}`; returns the investigation with its report and decision state. |
| `GET` | `/api/changes/investigations/{id}` | investigator, release manager | Returns a stored investigation of your tenant. |
| `POST` | `/api/changes/investigations/{id}/approval` | release manager | Send `{"approve": true, "reason": ...}` to decide a pending go decision. |
| `POST` | `/api/changes/investigations/{id}/publication` | release manager | Publishes an `outcome_unknown` decision after reconciliation. |
| `POST` | `/api/changes/investigations/{id}/feedback` | investigator, release manager | Send `{"rating": "up" \| "down", "comment": ...}`. |
| `POST` | `/api/changes/refresh` | release manager | Re-indexes changed workspace documents. |

Without a model key the API still starts, but audits and investigations return
503.

### Authentication and reviewers

Principals are configured in `API_PRINCIPALS`, a JSON list. Only the SHA-256
digest of each token is stored:

```json
[{"subject": "olu", "tenant": "demo", "roles": ["compliance_officer"],
  "token_sha256": "<sha256 hex of the token>"}]
```

Roles are `auditor`, `compliance_officer`, `investigator`, and
`release_manager`; `tenant` defaults to `demo`. Generate a token and its digest
with:

```powershell
python -c "import hashlib,secrets;t=secrets.token_urlsafe(32);print(t);print(hashlib.sha256(t.encode()).hexdigest())"
```

Without `API_PRINCIPALS` every protected endpoint answers 401.

- The reviewer is always the authenticated principal: `decided_by` and the
  agentbarrier decision record its subject. Approval bodies accept only
  `approve` and `reason`; a body that still sends `reviewer` is rejected with
  422.
- The principal who requested an audit or investigation (`requested_by`) cannot
  approve it (403), even with the reviewer role.
- Audits, investigations, and feedback belong to the requester's tenant;
  other tenants get 404.
- Feedback is kept per submitter.

The UI asks for the API token, keeps it in memory only, and sends it as a
bearer token. There is no rate limiting.

## Run

Copy `.env.example` to `.env` (git-ignored) and set `EXPLABS_API_KEY` and
`POSTGRES_PASSWORD`. Credentials are read only from the environment.

### Containers

```powershell
podman compose up --build
```

`docker compose` accepts the same arguments.

The stack runs these services:

- `backend`: the API on port 8003. The image installs the pinned MCP servers
  and runs them without downloads (`MCP_SERVER_LAUNCHER=installed`). It runs as
  the unprivileged `pwuser` with no capabilities.
- `frontend`: the UI at `http://localhost:5176`, served by unprivileged nginx
  (container port 8080, read-only file system) with a strict Content Security
  Policy.
- `db`: `pgvector/pgvector:pg18`.
- `ollama`: Ollama with `all-minilm`.
- `target-site`: nginx serving `target/` from a read-only file system. Audit
  `http://target-site/compliance/`; the release status page is
  `http://target-site/changes/`. It is reachable only because compose sets
  `EGRESS_INTERNAL_HOSTS=target-site`.

Published ports bind to `127.0.0.1` only, and every service runs with
`no-new-privileges`. Set `API_PRINCIPALS` in `.env` before starting the stack.

The model defaults to `http://host.containers.internal:4000/v1`, a model proxy
on the host. Set `EXPLABS_BASE_URL` to use a different one.

Observability: the backend joins the shared `agloom-observability_default`
network (alias `engineering-evidence-api`) and exports OTLP to
`otel-collector:4317`. Start `examples/observability` first, or remove that
network and the `OTEL_EXPORTER_OTLP_*` variables from `compose.yaml`. Prometheus
receives the metrics with `job="engineering-evidence-compliance"`, for example
`agloom_executions_total`, `agloom_policy_actions_total`, and
`engineering_evidence_compliance_audits_total{verdict}`.

PostgreSQL 18 keeps its data in `/var/lib/postgresql/18/docker`, so the
`postgres_data` volume is mounted at `/var/lib/postgresql`. A volume from an
older major version is not upgraded. Either remove it with
`podman compose down -v`, which keeps the indexes (they are rebuilt from
`data/` and `workspace/`) but loses audits, investigations, and approvals, or
move the data with `pg_dump`/`pg_restore`.

### Local

Requirements:

- Python 3.12 to 3.14 (`.python-version` pins 3.14) and uv;
- Node.js 24;
- PostgreSQL with pgvector, and Ollama with `all-minilm` (for example the `db`
  and `ollama` compose services).

The MCP servers start with `npx` at pinned versions.

```powershell
uv sync --frozen
python -m http.server 8080 --directory target    # in a separate terminal
$env:DATABASE_URL = "postgresql://evidence:<password>@127.0.0.1:55433/evidence"
$env:OLLAMA_URL = "http://127.0.0.1:11435"
$env:TARGET_SITE_URL = "http://127.0.0.1:8080/changes"
$env:EGRESS_INTERNAL_HOSTS = "127.0.0.1:8080"    # lets the browsers reach the local target
$env:BROWSER_CHANNEL = "chrome"                  # or msedge, or BROWSER_EXECUTABLE
uv run --frozen uvicorn backend.app:app --host 127.0.0.1 --port 8003 --env-file .env
cd frontend; npm install; npm run dev            # http://localhost:5176
```

The local audit target is `http://127.0.0.1:8080/compliance/`.

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | required | PostgreSQL with pgvector. |
| `EXPLABS_API_KEY`, `EXPLABS_BASE_URL`, `EXPLABS_MODEL` | key required; `https://api.experientiallabs.ai/v1` (compose: `http://host.containers.internal:4000/v1`); `gpt-5.6-luna` | OpenAI-compatible model. |
| `OLLAMA_URL`, `OLLAMA_EMBED_MODEL` | `http://127.0.0.1:11434`, `all-minilm` | Embeddings (384 dimensions). |
| `POLICIES_FILE` | `./data/policies.json` | Approved web policies. |
| `COMPLIANCE_WORKSPACE_DIR` | `./workspace/compliance` | Compliance filesystem MCP root. |
| `CHANGES_WORKSPACE_DIR` | `./workspace/changes` | Evidence documents (read-only MCP root). |
| `TARGET_SITE_URL` | `http://target-site/changes` | The only site the change investigator's browser may open. It must pass the outbound URL policy. |
| `API_PRINCIPALS` | empty (every protected endpoint answers 401) | Bearer-token principals, tenants, and roles. |
| `EGRESS_ALLOWED_PORTS` | `80,443` | Ports the browsers may reach. |
| `EGRESS_INTERNAL_HOSTS` | empty (compose: `target-site`) | Comma-separated `host` or `host:port` entries the browsers may reach although they resolve to private-use, unique-local, or loopback addresses. No other non-public address is ever allowed. |
| `EGRESS_MAX_REDIRECTS` | `5` | Redirect hops followed when checking an audited URL. |
| `MCP_SERVER_LAUNCHER` | `npx` | `installed` runs preinstalled server executables. |
| `BROWSER_EXECUTABLE`, `BROWSER_CHANNEL`, `BROWSER_SANDBOX`, `BROWSER_OUTPUT_DIR` | | Playwright MCP browser. Each area's profile is recreated under `BROWSER_OUTPUT_DIR` on every start. |
| `METRICS_ENABLED` | `false` | Turns on the structured log, OpenTelemetry, and Langfuse observers. |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_INSECURE`, `OTEL_SERVICE_NAME` | unset; `true` for `http://`; `engineering-evidence-compliance` | OTLP gRPC export. Nothing is exported without an endpoint. |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` | | Langfuse tracing. Set both keys or neither. |
| `AUDIT_TIMEOUT_SECONDS`, `INVESTIGATION_TIMEOUT_SECONDS`, `APPROVAL_TTL_SECONDS` | `240`, `240`, `86400` | Request deadlines and the approval window. |

## Tests

```powershell
$env:LANGGRAPH_STRICT_MSGPACK = "true"
uv run --frozen pytest
```

By default the suite runs offline. It composes the real runtime with:

- in-memory stores;
- a SQLite agentbarrier store;
- in-process FastMCP servers that mirror the real tool names;
- a scripted chat model.

To also run the PostgreSQL tests, set `EVIDENCE_TEST_DATABASE_URL` to a
disposable PostgreSQL database with pgvector. These include the store
conformance suites and the production wiring end to end. They drop and recreate
both areas' tables and the `agentbarrier` schema:

```powershell
podman run -d --rm --name evidence-test-db -e POSTGRES_USER=agloom `
  -e POSTGRES_PASSWORD=agloom -e POSTGRES_DB=evidence_test -p 55440:5432 `
  pgvector/pgvector:pg18
$env:EVIDENCE_TEST_DATABASE_URL = "postgresql://agloom:agloom@127.0.0.1:55440/evidence_test"
uv run --frozen pytest
```

The live tests (`-m live`) call a real model and real MCP servers. They serve
`target/` locally, allowlist it for the egress proxy, and run one audit and one
investigation end to end. They are
skipped unless `EXPLABS_API_KEY` is set.

```powershell
$env:EXPLABS_API_KEY = "<key>"; $env:EXPLABS_BASE_URL = "<OpenAI-compatible URL>"
$env:BROWSER_CHANNEL = "msedge"                  # or install: uv run playwright install chromium
uv run --frozen pytest -m live
```

## Persistence

| Table | Area | Contents |
|---|---|---|
| `compliance_policies` | compliance | Approved policies and their embeddings. |
| `compliance_refresh_state` | compliance | RefreshEngine fingerprints. |
| `compliance_audits` | compliance | Audits and their record state. |
| `compliance_register` | compliance | Recorded audit verdicts. |
| `compliance_feedback` | compliance | Reviewer feedback. |
| `engineering_documents` | changes | Evidence documents and their embeddings. |
| `engineering_refresh_state` | changes | RefreshEngine fingerprints. |
| `engineering_mcp_capabilities` | changes | Discovered MCP capabilities. |
| `engineering_feedback` | changes | Reviewer feedback. Idempotency keys are unique per tenant. |
| `engineering_behavior_state` | changes | BehaviorWeave pattern state. |
| `engineering_xai_records` | changes | agxai explainability records. |
| `engineering_investigations` | changes | Investigations and their decision state. |
| `engineering_release_register` | changes | Published release decisions. |
| schema `agentbarrier` | both | Policy actions, approvals, and audit receipts. |

At startup, feedback and agxai tables created by earlier versions of the
original apps are upgraded in place.

## Consolidated from

| Original | New location |
|---|---|
| `examples/web_compliance_auditor/backend/*` | `backend/compliance/*`, with shared code in `backend/*.py` |
| `examples/web_compliance_auditor/frontend/src/App.tsx` | `frontend/src/ComplianceAudits.tsx` (tab `#compliance`) |
| `examples/web_compliance_auditor/target/`, `workspace/` | `target/compliance/`, `workspace/compliance/` |
| `examples/web_compliance_auditor/tests/*` | `tests/compliance/*`, `tests/test_configuration.py`, `tests/test_observability.py` |
| `examples/web_compliance_auditor` API `/api/...` | `/api/compliance/...` |
| `examples/engineering_change_investigator/backend/*` | `backend/changes/*`, with shared code in `backend/*.py` |
| `examples/engineering_change_investigator/frontend/src/main.tsx` | `frontend/src/ChangeInvestigations.tsx` (tab `#changes`) |
| `examples/engineering_change_investigator/target/`, `workspace/` | `target/changes/`, `workspace/changes/` |
| `examples/engineering_change_investigator/tests/*` | `tests/changes/*` |
| `examples/engineering_change_investigator` API `/api/...` | `/api/changes/...` |

Changes from the original apps:

- Both run as one backend (API port 8003, UI 5176, db 55433, Ollama 11435).
- The test database variables `COMPLIANCE_TEST_DATABASE_URL` and
  `ENGINEERING_TEST_DATABASE_URL` are now `EVIDENCE_TEST_DATABASE_URL`.
- `WORKSPACE_DIR` is now `COMPLIANCE_WORKSPACE_DIR` and
  `CHANGES_WORKSPACE_DIR`.
- The MCP server ID prefixes `web-compliance-` and `engineering-` are now
  `compliance-` and `changes-`.
