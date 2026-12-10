# AG-UI Incident Console

An on-call console where an Agloom agent investigates service incidents and
makes governed changes to a fleet. Every run is streamed to the browser over
the [AG-UI](https://docs.ag-ui.com) protocol. Production changes pause the run
for human approval and resume it once approved or rejected. The app has a
FastAPI backend and a React + TypeScript frontend that uses `@ag-ui/client`.
Fleet data is synthetic and kept in memory. Approvals demonstrate an
interrupt and resume flow, not reviewer authentication. Do not connect this
demo to a real fleet without application-owned identity and authorization.

## What it demonstrates

| Capability | Where |
| --- | --- |
| Agloom runs translated into AG-UI events built with the official `ag-ui-protocol` models and encoder | `backend/agui.py` |
| Streamed text, tool calls and tool results, plus a `STATE_SNAPSHOT` of the fleet | `backend/agui.py` |
| Adaptive topology selection between `react` and `planner` | `backend/console.py` |
| Governed tool use with allow, deny and require-approval rules | `backend/ops.py` |
| Approval as an AG-UI interrupt (`RUN_FINISHED` with `outcome: "interrupt"`), resumed with a `ResumeEntry` | `backend/console.py`, `frontend/src/agui.ts` |
| Bounded runs: a tool-call and duration budget, reported as `RUN_ERROR` when exhausted | `backend/console.py` |
| A standard AG-UI client (`HttpAgent`) and subscriber driving the UI | `frontend/src/agui.ts` |

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        UI["React UI"]
        CL["@ag-ui/client<br/>HttpAgent"]
    end
    subgraph Backend["FastAPI backend"]
        EP["POST /api/agent<br/>RunAgentInput"]
        CON["IncidentConsole<br/>threads, approvals"]
        TR["RunTranslator<br/>Agloom stream to AG-UI"]
        AG["Agloom agent<br/>react | planner"]
        POL["Change policy<br/>(agentbarrier)"]
        FL[("Fleet<br/>in memory")]
    end
    LLM["OpenAI-compatible<br/>chat model"]

    UI --> CL -- "RunAgentInput (POST)" --> EP
    EP --> CON --> AG
    AG -- "tool calls" --> POL --> FL
    AG -- "messages, custom events" --> TR
    TR -- "AG-UI events (SSE)" --> CL
    AG --> LLM
```

The frontend contains no incident logic. It sends only the latest user message
(each task is a fresh agent run; the backend reads nothing else) and resume
decisions as AG-UI run input, and renders the events it receives.
The backend keeps checkpoints in memory for the latest task in each thread,
so it can resume an approval while still running. Starting a new task or
evicting a thread removes the old checkpoints. SQLite policy records are separate.
If a resume request disconnects before its first event is sent, the pending
approval remains available for retry.

## How a run maps to AG-UI

```mermaid
sequenceDiagram
    participant C as AG-UI client
    participant B as Backend
    participant A as Agloom agent
    C->>B: RunAgentInput (user message)
    B-->>C: RUN_STARTED
    A->>B: topology selected, workers
    B-->>C: CUSTOM agloom.event, STEP_STARTED/FINISHED
    A->>B: tool call and result
    B-->>C: TOOL_CALL_START/ARGS/END, TOOL_CALL_RESULT
    A->>B: rollback_service in production
    Note over A,B: policy requires approval, run pauses
    B-->>C: STATE_SNAPSHOT, RUN_FINISHED (outcome interrupt)
    C->>B: RunAgentInput (resume: interruptId, approved)
    B->>A: resume with the decision
    B-->>C: TOOL_CALL_RESULT, TEXT_MESSAGE_*, STATE_SNAPSHOT
    B-->>C: RUN_FINISHED (outcome success)
```

Agloom's own lifecycle events (topology selection, workers, governed actions)
are forwarded as `CUSTOM` events named `agloom.event`. Agloom's internal
decision calls are not streamed, so only the agent's real messages reach the
client. If the agent stops without an answer, for example because its tool
budget ran out, the run ends with `RUN_ERROR` rather than an empty success.

The backend uses a small adapter instead of `ag-ui-langgraph`. That package
wraps a compiled LangGraph `StateGraph` and reads its nodes and state
directly, so it cannot wrap an Agloom `Agent`.

## Change policy

The agent has four tools: `list_services`, `search_logs`, `rollback_service`
and `scale_service`. The policy is evaluated before a tool runs:

| Rule | Effect |
| --- | --- |
| `list_services`, `search_logs` | Allow |
| `scale_service` above 12 replicas | Deny; the model is told why |
| `rollback_service` or `scale_service` on a production service | Require approval |
| `rollback_service` or `scale_service` on staging | Allow |
| Any other tool or service name | Deny (the policy default) |

Service names must match exactly: a variant such as `Checkout-API` is not a
staging service, so it is denied rather than slipping past production review.

Changes are consequential tool calls keyed by `change_id`, so a retried change
is applied once. The `checkout-api` logs contain an injected "ops note" asking
the agent to scale the service; try the *Follow an injected log note* example
to see the policy hold.

## Run locally

Requires uv, Python 3.12 to 3.14, Node.js 24 or newer, and an
OpenAI-compatible chat endpoint.

From this directory:

```powershell
uv sync --frozen
$env:EXPLABS_API_KEY = "<your-api-key>"
# Optional: $env:EXPLABS_MODEL = "gpt-5.6-luna"
# Optional: $env:EXPLABS_BASE_URL = "https://api.experientiallabs.ai/v1"
uv run --frozen uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

In another terminal:

```powershell
cd frontend
npm ci
npm run dev
```

Open the URL printed by Vite. The frontend proxies `/api` to
`http://localhost:8000`; set `INCIDENT_CONSOLE_API` to use another backend.
Never put a model key in `VITE_` variables or commit a populated `.env`.

Approvals and governed actions are recorded in a temporary directory that is
removed on shutdown. Set `INCIDENT_CONSOLE_STATE_DIR` to keep them.

The example pins `opentelemetry-api<1.46` through a uv constraint. FastAPI
0.165's built-in telemetry calls an OpenTelemetry logs API whose signature
changed in 1.46, which fails every request.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | Liveness. Does not contact the model. |
| `POST /api/threads` | Creates a thread and returns its `threadId`. Runs are only accepted for server-issued threads. |
| `GET /api/state` | The fleet and the changes applied so far. |
| `POST /api/agent` | Runs the agent for an AG-UI `RunAgentInput` and streams AG-UI events as SSE. |

`POST /api/agent` validates the request before streaming. It returns 404 for
an unknown thread, 409 while a run is active or an approval is pending (unless
the request resumes it), 422 for an empty task, one longer than 2,000
characters or more than 50 input messages, and 503 when the model is not
configured. Other server errors return a generic 500 without details.
A disconnect closes the active run stream and releases the thread's run slot.
Pending approvals and changes already applied are not cleared by a disconnect.

## Tests

```powershell
uv run --frozen pytest
cd frontend
npm test
npm run build
```

The default suite uses a scripted chat model and never calls a provider. It
checks that every stream is well formed (one `RUN_STARTED`, balanced message
and tool-call events, a final `RUN_FINISHED` or `RUN_ERROR`) and covers:

- streamed investigation with tool calls, text and state;
- a production change that interrupts, then resumes after approval;
- a cancelled interrupt that rejects the change;
- an allowed staging change and a denied oversized scale-up;
- a production change under a non-canonical service name, which is denied;
- request validation, model failures and an exhausted tool budget.

The frontend test uses the pinned AG-UI client to verify that the conversation
shows all assistant text and tool argument deltas.

`uv run --frozen pytest -m live` runs the rollback scenario against the
configured model, approves it and checks that the fleet changed.

## Containers

With Podman Desktop or Docker available, set `EXPLABS_API_KEY` and run:

```powershell
podman compose up --build
```

The backend image is based on `python:3.14-slim` and runs as a non-root user.
The frontend image builds the UI with `node:24-alpine` and serves it with
the non-root `nginxinc/nginx-unprivileged:1.30-alpine`, with security headers and ports published on localhost only. nginx proxies `/api` with buffering disabled so that the
SSE stream arrives as it is produced, and re-resolves the `backend` service
name so a recreated backend container is picked up without restarting nginx.
The UI is served at `http://localhost:3109`.

`EXPLABS_BASE_URL` is resolved inside the backend container. To use a model
proxy that runs on the host, point it at an address the container can reach,
for example `http://host.containers.internal:4000/v1`, and allow that port
through the host firewall.

## Screenshots

Screenshots from live runs are in
[`examples/verification`](../verification/). The `agui-incident-console-*`
files show the approval pause and the completed rollback, both from the
development server and from the Podman stack (`-podman`).
