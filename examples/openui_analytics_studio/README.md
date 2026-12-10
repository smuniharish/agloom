# OpenUI Analytics Studio

A sales analytics studio where an Agloom agent answers questions about a
synthetic 2025 sales dataset. Each answer is an
[OpenUI](https://www.openui.com) Lang program, so it arrives as charts,
tables and follow-up suggestions rather than prose. The browser renders the
program with the OpenUI React `Renderer` while it streams. The app has a
FastAPI backend and a React and TypeScript frontend. The data is
deterministic and kept in memory.

## What it demonstrates

| Capability | Where |
| --- | --- |
| An Agloom `react` agent with typed, validated data tools | `backend/analytics.py`, `backend/studio.py` |
| The OpenUI system prompt generated from the component library at build time, with a drift check | `frontend/scripts/generate-prompt.mts`, `backend/openui_prompt.md` |
| Agloom runs streamed to the browser as server-sent events: topology, tool calls, text deltas, final answer | `backend/studio.py`, `backend/app.py` |
| Progressive rendering of OpenUI Lang with `@openuidev/react-lang` and the `openuiChatLibrary` components | `frontend/src/App.tsx` |
| Clicked follow-ups and component actions sent back as a new turn with their context | `frontend/src/App.tsx`, `backend/studio.py` |
| Server-owned conversation history that survives a page reload | `backend/studio.py`, `frontend/src/studio.ts` |
| Bounded runs: a tool-call and duration budget | `backend/studio.py` |

This follows OpenUI's direct-provider setup. The app generates the prompt,
calls the model through Agloom, stores the history and renders the output
itself. It does not use the OpenUI cloud or a gateway.

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        UI["React UI"]
        R["OpenUI Renderer<br/>openuiChatLibrary"]
    end
    subgraph Backend["FastAPI backend"]
        EP["POST /api/threads/{id}/turns"]
        ST["AnalyticsStudio<br/>threads, history"]
        TR["StreamTranslator<br/>Agloom stream to JSON events"]
        AG["Agloom agent<br/>react"]
        DS[("Sales dataset<br/>in memory")]
    end
    P["openui_prompt.md<br/>generated at build time"]
    LLM["OpenAI-compatible<br/>chat model"]

    UI -- "question or action" --> EP --> ST --> AG
    P --> AG
    AG -- "tool calls" --> DS
    AG --> LLM
    AG --> TR -- "SSE" --> UI
    UI --> R
```

## How a turn flows

```mermaid
sequenceDiagram
    participant U as Browser
    participant B as Backend
    participant A as Agloom agent
    U->>B: POST /api/threads
    B-->>U: threadId
    U->>B: POST /turns {content}
    B-->>U: run_started, topology
    A->>B: tool call and result
    B-->>U: tool_started, tool_finished
    A->>B: OpenUI Lang tokens
    B-->>U: delta (rendered progressively)
    B-->>U: run_finished {answer}
    Note over U: user clicks a follow-up
    U->>B: POST /turns {content, context}
    B-->>U: next answer, using stored history
```

Each SSE frame is `data: {json}`. The event types are `run_started`,
`topology`, `tool_started`, `tool_finished`, `delta`, `run_finished` and
`run_error`. If the agent stops without an answer, for example because its
tool budget ran out, the turn ends with `run_error` and nothing is stored.

## The OpenUI prompt

The backend's system prompt is the analyst instructions followed by
`backend/openui_prompt.md`. That file is generated from the same component
library the frontend renders with:

```powershell
cd frontend
npm run prompt        # regenerate backend/openui_prompt.md
npm run prompt:check  # fail if it no longer matches the installed library
```

Run `npm run prompt` after upgrading any `@openuidev` package. The prompt
uses the chat library's own prompt options. The agent puts the tool data
directly into the program, so it does not use `Query()`.

## Security

- History is kept on the server per thread. The client sends only the new
  message and, for a clicked action, its context.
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

The frontend pins patched KaTeX and `@ag-ui/core` for OpenUI's transitive
dependencies. Recheck the overrides when upgrading OpenUI.

Open the URL printed by Vite. The frontend proxies `/api` to
`http://localhost:8000`; set `ANALYTICS_STUDIO_API` to use another backend.

The example pins `opentelemetry-api<1.46` through a uv constraint. FastAPI
0.165's built-in telemetry calls an OpenTelemetry logs API whose signature
changed in 1.46, which fails every request.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | Liveness. Does not contact the model. |
| `POST /api/threads` | Creates a thread and returns its `threadId`. |
| `GET /api/threads/{id}` | The thread's stored messages. |
| `POST /api/threads/{id}/turns` | Runs one turn for `{content, context?}` and streams the events above. |

Requests are validated before streaming. The API returns 404 for an unknown
thread, 409 while a reply is streaming for the thread, 422 for an empty or
oversized message or context, and 503 when the model is not configured.
If the client disconnects, the backend closes the turn stream and releases the
thread's run slot.

## Tests

```powershell
uv run --frozen pytest
cd frontend
npm run prompt:check
npm run build
```

The default suite uses a scripted chat model and never calls a provider. It
covers:

- breakdowns that reconcile with the KPI totals, and tool argument validation;
- the system prompt matching the generated OpenUI prompt;
- a streamed turn with tool events and an OpenUI answer, then stored history;
- a failed turn that reports `run_error` and is not stored;
- request validation and unknown threads.

`uv run --frozen pytest -m live` asks the configured model a question and
checks that the answer is an OpenUI program whose figures come from the
tools.

## Containers

With Podman Desktop or Docker available, set `EXPLABS_API_KEY` and run:

```powershell
podman compose up --build
```

The backend image is based on `python:3.14-slim` and runs as a non-root user.
The frontend image builds the UI with `node:24-alpine` and serves it with
the non-root `nginxinc/nginx-unprivileged:1.30-alpine`, with security headers and ports published on localhost only. nginx proxies `/api` with buffering disabled so the
stream arrives as it is produced. The UI is served at `http://localhost:3110`
and the API at `http://localhost:8110`.

`EXPLABS_BASE_URL` is resolved inside the backend container. To use a model
proxy that runs on the host, point it at an address the container can reach,
for example `http://host.containers.internal:4000/v1`.

## Screenshots

Screenshots from live runs are in
[`examples/verification`](../verification/). The
`openui-analytics-studio-*` files show a rendered answer and a follow-up
turn, from the development server and from the Podman stack (`-podman`).
