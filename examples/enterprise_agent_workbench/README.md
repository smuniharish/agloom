# Enterprise Agent Workbench

One FastAPI backend and one React/Vite UI that bring three governed Agloom
agents together:

- **Knowledge**: cited answers from an enterprise knowledge base.
- **Customer support**: a grounded order and policy assistant with a
  guardrail and human-reviewed feedback.
- **Incident RCA**: evidence-led root cause analysis for seeded incidents.

The UI has one tab per area (`#knowledge`, `#support`, `#rca`). All seed data
in `data/` is **fictional and demonstration-only**. Conversations, feedback and
reports live in process memory; nothing is written to disk.

## Areas

### Knowledge (`backend/knowledge/`, `frontend/src/knowledge/`)

- Six documents (`data/documents.json`) on access, security, leave, expenses,
  deployments and privacy. The UI shows the catalog, suggested questions and a
  chat with cited passages.
- Lexical passage retrieval (`index.py`); the best matches go into the
  question. It needs shared terms and can miss synonyms.
- Agloom **ReAct** agent with recursion disabled (`ExecutionLimits(max_depth=0)`).
  Read-only tools: `search_knowledge` and `read_passage`.
- Citations must refer to passages supplied to or read by the agent during the
  request; an answer without valid citations fails with 502.
- Conversation history: 12 turns per conversation, 100 conversations per
  process. At capacity a new conversation evicts the least recently used idle
  one (503 only when all are in use); support conversations work the same way
  with 10 turns.

### Customer support (`backend/chatbot/`, `frontend/src/chatbot/`)

- Seeded customers, orders (`data/customers.json`) and approved policies
  (`data/policies.json`). Try `CUST-1024` with `ORD-5001`, or `CUST-2048` with
  `ORD-6001`.
- Agloom **ReAct** agent; the conversation ID is the LangGraph `thread_id`.
  Read-only tools: `order_status` (only the order the backend verified for the
  customer and question) and `policy_lookup`.
- Structured drafts with `agent.with_structured_output(StructuredOutputConfig(parser=ParserRequest(target=Draft)))` (xstructured).
  A malformed or ungrounded draft gets one correction round, then 502. Order
  fields in responses always come from the store.
- `stop-repeated-lookup` guardrail: a BehaviorWeave `repeated_tool_call`
  policy applied through `BehaviorWeaveMiddleware` and Agloom's
  `behavior_signals` bridge. The third identical lookup in a conversation is not
  executed and the response reports `guardrail.status = "intervened"`. When the
  guardrail stops the run, the answer states that repeated lookups were stopped
  and repeats the verified order fields from the store, without citations.
- Feedback through `FeedbackManager` (feedback-manager): ratings and
  corrections become separate records, resubmissions are deduplicated with an
  idempotency key, and resolution requires the `X-Review-Token` header to match
  the server-only `REVIEW_TOKEN`. Resolutions never rewrite seed policies.
  Feedback works without a configured model.
- No customer authentication: a seeded customer ID is not proof of identity.

### Incident RCA (`backend/rca/`, `frontend/src/rca/`)

- Two seeded incidents (`data/incidents.json`) with events, timestamped logs
  and metric readings.
- The backend gathers a bounded evidence bundle with
  `agent.aexecute_capability(...)`, governed by the same tool policy as the
  model's calls.
- Agloom **pipeline** topology with stages `hypothesize`, `verify` and
  `report`; every stage can call `get_incident`, `get_logs` and `get_metrics`.
- Typed `RcaReport` through `agent.with_structured_output(StructuredOutputConfig(parser=ParserRequest(target=RcaReport)))`. The
  server checks that every evidence ID belongs to the selected incident, fills
  in authoritative citation text and timestamps, and rejects fabricated
  citation metadata. A failing report gets one correction round, then 502.
- Confidence is a model judgment, not a calibrated probability; reports need
  human review.

## Tool policies

Each area has its own agentbarrier `PolicyManager` (in-memory
`SQLiteRuntimeStore`, stateless checks, `on_denied="inform_model"`). Anything a
rule does not allow is denied, not executed, and emitted as a `ToolCallDenied`
event. No tool is consequential.

| Area | Policy version | Allowed tools |
| --- | --- | --- |
| Knowledge | `enterprise-knowledge-assistant-v1` | `search_knowledge`, `read_passage` |
| Support | `qa-customer-chatbot-v1` | `order_status`, `policy_lookup` |
| RCA | `rca-generator-v1` | `get_incident`, `get_logs`, `get_metrics`, only for seeded incident IDs |

Direct RCA capability calls for an unknown incident raise
`PolicyViolationError`. Each area's `governance` endpoint publishes its policy.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Overall `status`, `model_configured`, Agloom features, observability and per-area health |
| GET | `/api/knowledge/health` | Knowledge status and document count |
| GET | `/api/knowledge/governance` | Evidence and citation rules, tool scope, tool policy |
| GET | `/api/knowledge/documents` | Document catalog |
| POST | `/api/knowledge/chat` | `{"question": "...", "conversation_id": "..."?}` → answer and citations |
| GET | `/api/knowledge/conversations/{conversation_id}` | Recent turns |
| GET | `/api/chat/health` | Support status, customer and policy counts |
| GET | `/api/chat/governance` | Evidence policy, tool policy, guardrail, feedback review rule |
| POST | `/api/chat` | `{"message": "...", "customer_id": "CUST-1024", "conversation_id": "..."?}` → answer, verified order, sources, guardrail |
| POST | `/api/chat/feedback` | `{"message_id": "...", "rating": "up"\|"down", "correction": "..."}` |
| GET | `/api/chat/feedback/{message_id}` | Feedback status for an answer |
| POST | `/api/chat/feedback/{feedback_id}/resolve` | Human review; requires `X-Review-Token` |
| GET | `/api/rca/health` | RCA status and incident count |
| GET | `/api/rca/governance` | Evidence policy, tool policy, report schema, review requirement |
| GET | `/api/rca/incidents` | Incident metadata |
| POST | `/api/rca/analyze` | `{"incident_id": "INC-2026-041"}` → `RcaReport` |

Status codes: 404 for an unknown conversation or incident, 422 for invalid
input, 503 when the model is not configured, 502 for model, grounding or
validation failures. Health endpoints never contact the model or return
secrets.

## Run locally

Requires uv, Python 3.12 to 3.14 (`.python-version` selects 3.14), Node.js 24+
and an OpenAI-compatible chat endpoint. From this directory:

```powershell
uv sync --frozen
$env:EXPLABS_API_KEY = "<your key>"
$env:EXPLABS_BASE_URL = "https://api.experientiallabs.ai/v1" # optional default
$env:EXPLABS_MODEL = "gpt-5.6-luna" # optional default
$env:REVIEW_TOKEN = "<random secret>" # needed to resolve feedback
uv run --frozen uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

In another terminal:

```powershell
cd frontend
npm ci
npm run dev
```

Open the Vite URL; it proxies `/api` to port 8000. For a separately hosted UI,
set `VITE_API_BASE_URL` to the API prefix (for example
`http://localhost:8000/api`) at build time and set `CORS_ORIGINS` on the
backend to a comma-separated list of allowed origins. Never put model
credentials or the review token in `VITE_` variables or a committed `.env`.

## Containers

With Podman (or Docker) available, set `EXPLABS_API_KEY` and run from this
directory:

```powershell
podman compose up --build
```

- UI: `http://localhost:3101` (nginx proxies `/api` to the backend).
- API: `http://localhost:8101`.
- Feedback resolution stays disabled (503) unless you set `REVIEW_TOKEN`;
  compose has no default token.
- Inside the container, `EXPLABS_BASE_URL` defaults to
  `http://host.containers.internal:4000/v1` (a model proxy on the host).
- The backend image is `python:3.14-slim` with locked uv dependencies, running
  as a non-root user. The frontend is built with `node:24-alpine` and served by
  the non-root `nginxinc/nginx-unprivileged:1.30-alpine`, with security headers and ports published on localhost only.

## Observability

Telemetry is off by default. With `AGLOOM_OBSERVABILITY_ENABLED=true` the
service:

- logs every Agloom event with structlog;
- records OpenTelemetry spans and metrics with the service name
  `enterprise-agent-workbench` (override with `OTEL_SERVICE_NAME`) and
  `service.instance.id` `<hostname>/api`. All three areas share one set of
  providers; events carry the area's `application_id`
  (`enterprise-knowledge-assistant`, `qa-customer-chatbot`, `rca-generator`)
  and `tenant_id` metadata;
- exports over OTLP gRPC to `OTEL_EXPORTER_OTLP_ENDPOINT` (set
  `OTEL_EXPORTER_OTLP_INSECURE=true` for plaintext); without an endpoint nothing
  is exported;
- traces runs in Langfuse when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`
  are both set (`LANGFUSE_BASE_URL` is optional).

Metrics include `agloom.executions` (labelled `agloom.execution.status` and
`agloom.topology`), `agloom.execution.duration`, `agloom.executions.active`,
`agloom.events` and `agloom.policy.actions` (labelled `agloom.policy.outcome`).
In Prometheus they appear as `agloom_executions_total` and so on with
`job="enterprise-agent-workbench"`. The `observability` object in health and
governance responses reports `enabled`, `otlp` and `langfuse`, never endpoints
or credentials. On shutdown every area closes its agent and observers, then the
OpenTelemetry providers flush and shut down.

## Tests

```powershell
$env:LANGGRAPH_STRICT_MSGPACK = "true"
uv run --frozen pytest
cd frontend
npm run build
```

The offline suite (`tests/knowledge`, `tests/support`, `tests/rca` and shared
tests) drives the real Agloom agents with a scripted chat model, so no request
reaches a model provider. It covers retrieval and citations, conversation
history, order scoping and grounding, draft correction, the BehaviorWeave
guardrail, feedback idempotency and review, the RCA pipeline and citation
validation, every tool policy and its denials, missing configuration, CORS,
aggregate health and telemetry.

Run `uv run --frozen pytest -m live` to exercise all three areas against the
configured model. It loads the repository-root `.env` when present; variables
already set in the environment take precedence.

## Safety

This is a demo, not an authenticated multi-tenant service. Before using real
company or customer data, add identity and authorization (including
per-document access and feedback-status access), rate limits, persistent
storage with retention controls and audit retention. Do not enter passwords,
payment details or real personal data.

## Consolidated from

| Original app | New location |
| --- | --- |
| `examples/enterprise_knowledge_assistant` | `backend/knowledge/`, `frontend/src/knowledge/`, `tests/knowledge/`, `data/documents.json`; API moved from `/api/*` to `/api/knowledge/*` |
| `examples/qa_customer_chatbot` | `backend/chatbot/`, `frontend/src/chatbot/`, `tests/support/`, `data/customers.json`, `data/policies.json`; `/api/chat` is unchanged, other routes moved under `/api/chat/*` (for example `/api/feedback` → `/api/chat/feedback`) |
| `examples/rca_generator` | `backend/rca/`, `frontend/src/rca/`, `tests/rca/`, `data/incidents.json`; API moved from `/api/*` to `/api/rca/*` |

Shared code (model factory, observability, read-only policy setup, text
helpers, lazy agent lifecycle and the HTTP client) lives in `backend/*.py` and
`frontend/src/shared/`. The three compose stacks (ports 3101–3103 and
8101–8103) are replaced by one stack on 3101 and 8101.