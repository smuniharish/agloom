# Technology stack

## Runtime summary

Agloom is a Python library, not a hosted service. It supports Python 3.12,
3.13, and 3.14. The seven reference apps are separate FastAPI and React
projects; CI builds their Vite/TypeScript frontends on Node.js 24.

## Production frameworks and dependencies

| Layer | Dependencies and purpose |
| --- | --- |
| Execution | LangChain and LangGraph provide chat models, middleware, runnables, graphs, and checkpoints. |
| Configuration and output | Pydantic and jsonschema validate contracts; protobuf supports A2A; xstructured handles structured output. |
| Tool policy and discovery | agentbarrier governs calls; MCP Capability Router connects remote capabilities; agskillmanager discovers registered skills; isolattice supplies the sandbox tool. |
| Runtime extensions | BehaviorWeave, ContextSage, Feedback Manager, Refresh Engine, Sufficiency Engine, ResourceRa, ParseFabric, RetrievalLoom, and agxai integrate with the agent or loop. |
| Protocols and telemetry | The A2A SDK supplies protocol handlers and clients. OpenTelemetry API, SDK, and the OTLP gRPC exporter provide instrumentation; structlog provides structured logs. |

PostgreSQL checkpoints and policy storage, SQLite checkpoints, and Langfuse
are package extras. Provider-specific model clients are installed separately.
See [Installation](../getting-started/installation.md) for dependency roles.

## Development toolchain

uv manages Python environments and lockfiles; `uv_build` produces the Python
distribution. Ruff lints and formats, Pyrefly checks types, and pytest and
Hypothesis cover behavior. Zensical and mkdocstrings build the docs. The
reference apps use npm with independent frontend lockfiles. Container bases
vary by app: for example, Workbench uses Python slim and non-root nginx; Studio
also uses a Playwright base image for browser-dependent work.

## Key commands

From the repository root, `uv sync --locked` installs development dependencies,
`uv run pytest` runs the core suite, and `uv run zensical build --strict`
builds the docs. See [Contributing](../project/contributing.md) for the full
checklist.

## Environment and configuration

`AgentConfig` describes in-process behavior. Each reference app owns its
Compose and runtime configuration. `.env.example` files show what callers
or operators supply; real credentials stay outside version control.

## Evidence

- `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`
- `examples/enterprise_agent_workbench/backend.Containerfile`,
  `examples/enterprise_agent_workbench/frontend/package.json`
- `examples/project_engineering_studio/backend/Containerfile`, `.env.example`
