# Reference application dependency audit

This audit covers the direct dependencies of the eleven reference
applications in this directory. Agloom's own dependencies are covered in
[`docs/project/DEPENDENCY_CAPABILITY_MATRIX.md`](../docs/project/DEPENDENCY_CAPABILITY_MATRIX.md).
Versions are the ones resolved in each application's `uv.lock` and
`frontend/package-lock.json`.

```mermaid
flowchart TB
    subgraph Core["agloom (core)"]
        A["LangChain, LangGraph, agentbarrier,<br/>OpenTelemetry, ecosystem packages"]
    end
    subgraph Apps["Reference applications"]
        W["FastAPI + uvicorn<br/>HTTP and SSE"]
        M["langchain-openai<br/>chat model"]
        UI["UI protocol SDKs<br/>a2ui-core, ag-ui-protocol,<br/>@a2ui/*, @ag-ui/client, @openuidev/*"]
        S["Storage and jobs<br/>psycopg, pgvector, procrastinate"]
    end
    Apps --> Core
    UI -. "never a core dependency" .- Core
```

## Rules the applications follow

- Agloom is installed from the repository (`agloom = { path = "../..",
  editable = true }`), so every application tests the current source.
- UI protocols (A2UI, AG-UI, OpenUI) are application dependencies only.
  Agloom's `pyproject.toml` and `src/` contain no reference to them.
- Direct dependencies are declared with a lower bound and the next major
  version as the upper bound, and locked with `uv lock`. Each `uv.lock`
  passes `uv lock --check`.
- Every application constrains `opentelemetry-api<1.46` through
  `[tool.uv] constraint-dependencies`. FastAPI 0.165's built-in telemetry
  calls an OpenTelemetry logs API whose signature changed in 1.46, so every
  request fails with 1.46. Agloom itself supports 1.46; the constraint
  belongs to FastAPI and lives only in the applications.
- A dependency is direct only if the application imports it. Packages that
  arrive through Agloom (for example LangGraph) are not repeated unless the
  application imports them itself.

## Python dependencies

Common to every application: `fastapi` 0.165, `uvicorn` 0.55,
`langchain-openai` 1.8, `pydantic` 2.14 and `agloom` 3.0.0.

| Application | Additional direct dependencies (locked) | Why |
|---|---|---|
| A2UI Support Desk | `a2ui-core` 0.8.0, `agentbarrier` 1.1.0, `langchain-core` 1.9.0, `langgraph` 1.2.25 | A2UI v1.0 message models and validation; refund policy; `InMemorySaver` and `Command` for approval resumes |
| AG-UI Incident Console | `ag-ui-protocol` 1.0.0, `agentbarrier` 1.1.0, `langchain-core` 1.9.0, `langgraph` 1.2.25 | AG-UI event models and encoder; change policy; `InMemorySaver` and `Command` for interrupts |
| OpenUI Analytics Studio | `langchain-core` 1.9.1 | Tools and model types. OpenUI is frontend only. |
| OpenUI over AG-UI Analytics Desk | `ag-ui-protocol` 1.0.0, `langchain-core` 1.9.1 | AG-UI event models and encoder |
| Enterprise Knowledge Assistant | `agloom[langfuse]`, `agentbarrier` 1.1.0, `langchain-core` 1.9.0 | Tracing; read-only tool policy |
| QA Customer Chatbot | `agloom[langfuse]`, `agentbarrier`, `behaviorweave` 1.3.0, `feedback-manager` 0.3.1, `xstructured` 1.0.1 | Guardrails, feedback capture, structured drafts |
| RCA Generator | `agloom[langfuse]`, `agentbarrier`, `xstructured` 1.0.1 | Structured RCA output |
| Web Compliance Auditor | `agloom[langfuse,postgres]`, `mcp-capability-router` 3.0.0, `pgvector` 0.5.1, `psycopg` 3.3.9, `refresh-engine` 2.0.0, `contextsage` 2.0.0, `behaviorweave`, `feedback-manager`, `xstructured`, `langchain-ollama` 1.2.0 | MCP browser evidence, vector retrieval, local embeddings, governed publication |
| Engineering Change Investigator | As the auditor, plus `agxai[langgraph]` 2.0.1 and `langchain` 1.5.2 | Explainability of the release decision |
| Autonomous Product Studio | `agloom[langfuse,postgres]`, `alembic` 1.20.1, `sqlalchemy` 2.1.9, `procrastinate` 3.12.0, `pyjwt` 2.15.1, `mcp-capability-router`, `contextsage`, `langgraph-checkpoint-postgres` 3.2.1 | Schema migrations, durable background jobs, Keycloak tokens, Playwright MCP |
| Continuous Evidence Lab | `agloom[langfuse,postgres]`, `alembic`, `sqlalchemy`, `procrastinate`, `pyjwt`, `pgvector`, `psycopg` | Durable refresh jobs, review workflow, Keycloak tokens |

The A2UI, AG-UI and both OpenUI applications resolve `fastapi` 0.165.1;
the others were locked earlier at 0.165.0. Both satisfy `>=0.165.0,<1`.

## Frontend dependencies

Every frontend uses React 19.3, TypeScript 7.0 and Vite 8 with
`@vitejs/plugin-react` 6.

| Application | Runtime packages (locked) | Notes |
|---|---|---|
| A2UI Support Desk | `@a2ui/react` 0.17.0, `@a2ui/web_core` 0.17.0, `@a2ui/markdown-it` 0.2.5, `zod` 3.25.76 | The official A2UI React renderer and catalogue |
| AG-UI Incident Console | `@ag-ui/client` 1.0.5, `react-markdown` 10.1.0 | `HttpAgent` and subscriber |
| OpenUI Analytics Studio | `@openuidev/react-lang` 1.2.1, `@openuidev/lang-core` 1.2.1, `@openuidev/react-ui` 0.20.3, `zod` 4.6.7, `zustand` 4.5.7 | `zod` and `zustand` are peer dependencies of `@openuidev/react-ui`. `tsx` 4.23 runs the prompt generator at build time. |
| OpenUI over AG-UI Analytics Desk | As the studio, plus `@ag-ui/client` 1.0.5 | |
| Autonomous Product Studio, Continuous Evidence Lab | `keycloak-js` 26.2.4 | Sign-in |
| Other applications | React only | |

## Protocol compatibility decisions

| Decision | Reason |
|---|---|
| `ag-ui-langgraph` is not used | It wraps a compiled LangGraph `StateGraph` and reads its nodes and state. An Agloom `Agent` is not a `StateGraph`, so the applications translate Agloom's stream to AG-UI events in a small adapter (`backend/agui.py`) built on the official `ag-ui-protocol` models and `EventEncoder`. |
| OpenUI's `agUIAdapter` is not used | `@openuidev/react-headless` 0.20.3 depends on `@ag-ui/core` `^0.0.53`, a pre-1.0 line, and brings the chat store and an `ai` SDK peer dependency. The OpenUI over AG-UI desk uses `@ag-ui/client` 1.0.5 and passes the streamed text to the OpenUI `Renderer`. |
| OpenUI is used in direct-provider mode | The prompt is generated from the installed component library (`npm run prompt`, checked by `npm run prompt:check`). No OpenUI cloud or gateway is involved. |
| There is no Python OpenUI parser | The backend returns OpenUI Lang as text; parsing and validation happen in the browser. When a program does not parse, the UI shows the raw text instead of an empty card. |

## Findings

| Finding | Status |
|---|---|
| `langgraph` was a direct dependency of both OpenUI applications without being imported | Fixed: removed and relocked; it still arrives through Agloom |
| FastAPI 0.165 telemetry fails with `opentelemetry-api` 1.46 | Mitigated in every application with a uv constraint |
| npm blocks the install scripts of `@openuidev/lang-core` (telemetry only) and `esbuild` | Accepted: the build and tests pass without them |
| The OpenUI frontends produce a bundle of about 2.2 MB, mostly the component library and charts | Accepted for a reference application; `chunkSizeWarningLimit` is raised to 2600 kB |
| Autonomous Product Studio lists `vite`, `typescript` and `@vitejs/plugin-react` as runtime dependencies | Open: harmless, because the image builds with `npm ci` and serves static files, but they belong in `devDependencies` |
