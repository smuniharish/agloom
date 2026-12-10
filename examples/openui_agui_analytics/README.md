# OpenUI over AG-UI: Analytics Desk

The [OpenUI Analytics Studio](../openui_analytics_studio/) with the
[AG-UI](https://docs.ag-ui.com) protocol as the transport. An Agloom agent
answers sales questions with [OpenUI](https://www.openui.com) Lang programs.
The backend streams each run as standard AG-UI events and the browser
consumes them with `@ag-ui/client`. The streamed text is rendered with the
OpenUI React `Renderer`, and a side panel counts the AG-UI events received.
The app has a FastAPI backend and a React and TypeScript frontend. The data
is synthetic and kept in memory.

## What it demonstrates

| Capability | Where |
| --- | --- |
| Agloom runs translated into AG-UI events with the official `ag-ui-protocol` models and encoder | `backend/agui.py` (shared with the [AG-UI Incident Console](../agui_incident_console/)) |
| OpenUI Lang carried in `TEXT_MESSAGE_*` events, with the final program in the `RUN_FINISHED` result | `backend/desk.py` |
| A standard AG-UI client (`HttpAgent`) and subscriber driving the UI | `frontend/src/agui.ts` |
| Progressive OpenUI rendering of the streamed message buffer | `frontend/src/App.tsx` |
| Clicked follow-ups sent as a new run, with the action context in `forwardedProps` | `frontend/src/App.tsx`, `backend/desk.py` |
| Server-owned history: client-sent assistant messages are ignored | `backend/desk.py` |
| The OpenUI system prompt generated from the component library at build time | `frontend/scripts/generate-prompt.mts` |

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        UI["React UI<br/>AG-UI events panel"]
        CL["@ag-ui/client<br/>HttpAgent"]
        R["OpenUI Renderer"]
    end
    subgraph Backend["FastAPI backend"]
        EP["POST /api/agent<br/>RunAgentInput"]
        DK["AnalyticsDesk<br/>threads, history"]
        TR["RunTranslator<br/>Agloom stream to AG-UI"]
        AG["Agloom agent<br/>react"]
        DS[("Sales dataset<br/>in memory")]
    end
    LLM["OpenAI-compatible<br/>chat model"]

    UI --> CL -- "RunAgentInput (POST)" --> EP --> DK --> AG
    AG -- "tool calls" --> DS
    AG --> LLM
    AG --> TR -- "AG-UI events (SSE)" --> CL
    CL -- "text buffer, result" --> R --> UI
```

## How a run maps to AG-UI

```mermaid
sequenceDiagram
    participant C as AG-UI client
    participant B as Backend
    participant A as Agloom agent
    C->>B: RunAgentInput (user message)
    B-->>C: RUN_STARTED
    A->>B: topology selected
    B-->>C: CUSTOM agloom.event, STEP_STARTED/FINISHED
    A->>B: tool call and result
    B-->>C: TOOL_CALL_START/ARGS/END, TOOL_CALL_RESULT
    A->>B: OpenUI Lang tokens
    B-->>C: TEXT_MESSAGE_START/CONTENT/END
    B-->>C: RUN_FINISHED result {answer, format: "openui-lang", topology, tool_results}
    Note over C: user clicks a follow-up
    C->>B: RunAgentInput (new user message, forwardedProps.context)
```

If the agent stops without an answer, for example because its tool budget
ran out, the run ends with `RUN_ERROR` and nothing is stored.

## Why not OpenUI's `agUIAdapter`

`@openuidev/react-headless` ships an `agUIAdapter` for its chat store. At
version 0.20.3 it depends on `@ag-ui/core` `^0.0.53`, a pre-1.0 release, and
it brings in the chat store and its `ai` SDK peer dependency. The backend
here uses `ag-ui-protocol` 1.x. Instead, the app uses `@ag-ui/client` 1.x
directly and passes the streamed text to the OpenUI `Renderer`. That keeps
both packages on their stable 1.x lines and needs about 60 lines of glue in
`frontend/src/agui.ts`.

## Security

- History is kept on the server per thread. Only the newest user message in
  `RunAgentInput.messages` is read, so a client cannot rewrite earlier turns.
- Messages are limited to 2,000 characters and action context to 2,000
  characters of JSON. Earlier conversation is trimmed to 16,000 characters,
  and each thread stores at most its 40 most recent messages.
- The prompt tells the model that tool results are data, not instructions.
- `open_url` actions are opened only for `http` and `https` URLs, through
  OpenUI's `safeOpenUrl`.
- The model key is read on the server only. Never put it in a `VITE_`
  variable or commit a populated `.env`.
- At most 200 threads are kept. When full, the least recently used idle
  thread is evicted; if every thread is busy, new threads get 503.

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

The frontend pins patched KaTeX and uses the same `@ag-ui/core` version for
the transport and OpenUI's headless renderer. Recheck the dependency
overrides when upgrading OpenUI.

Open the URL printed by Vite. The frontend proxies `/api` to
`http://localhost:8000`; set `ANALYTICS_DESK_API` to use another backend.
Run `npm run prompt` after upgrading any `@openuidev` package; it regenerates
`backend/openui_prompt.md`.

The example pins `opentelemetry-api<1.46` through a uv constraint. FastAPI
0.165's built-in telemetry calls an OpenTelemetry logs API whose signature
changed in 1.46, which fails every request.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | Liveness. Does not contact the model. |
| `POST /api/threads` | Creates a thread and returns its `threadId`. Runs are only accepted for server-issued threads. |
| `GET /api/threads/{id}` | The thread's stored messages. |
| `POST /api/agent` | Runs the agent for an AG-UI `RunAgentInput` and streams AG-UI events as SSE. |

`POST /api/agent` validates the request before streaming. It returns 404 for
an unknown thread, 409 while a run is active, 422 for a missing, empty or
oversized message or context or more than 50 messages, and 503 when the
model is not configured. Other server errors return a generic 500. The
frontend sends only the newest user message; history stays on the server.
If the client disconnects, the backend closes the run stream and releases the
thread's run slot.

## Tests

```powershell
uv run --frozen pytest
cd frontend
npm test
npm run prompt:check
npm run build
```

The default suite uses a scripted chat model and never calls a provider. The
dataset and tools are covered by the studio's tests, so this suite covers
the AG-UI layer:

- a run that streams well-formed AG-UI events and finishes with the OpenUI
  program in its result;
- server-owned history, and action context arriving in `forwardedProps`;
- a failed run that ends with `RUN_ERROR` and is not stored;
- request validation and unknown threads.

The frontend test checks that the pinned AG-UI client displays each draft
delta before rendering the final OpenUI program.

`uv run --frozen pytest -m live` runs a question against the configured model
and checks that the AG-UI stream finishes with an OpenUI program.

## Containers

With Podman Desktop or Docker available, set `EXPLABS_API_KEY` and run:

```powershell
podman compose up --build
```

The backend image is based on `python:3.14-slim` and runs as a non-root user.
The frontend image builds the UI with `node:24-alpine` and serves it with
the non-root `nginxinc/nginx-unprivileged:1.30-alpine`, with security headers and ports published on localhost only. nginx proxies `/api` with buffering disabled so the SSE
stream arrives as it is produced. The UI is served at `http://localhost:3111`
and the API at `http://localhost:8111`.

`EXPLABS_BASE_URL` is resolved inside the backend container. To use a model
proxy that runs on the host, point it at an address the container can reach,
for example `http://host.containers.internal:4000/v1`.

## Screenshots

Screenshots from live runs are in
[`examples/verification`](../verification/). The `openui-agui-analytics-*`
files show a rendered answer with the AG-UI events panel and a follow-up
run, from the development server and from the Podman stack (`-podman`).
