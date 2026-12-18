# Codebase structure

## Top-level map

| Path | Contents |
| --- | --- |
| `src/agloom/` | Published library and typed public API. |
| `tests/`, `benchmarks/` | Core tests, example and packaging checks, and runtime benchmarks. |
| `examples/` | Numbered scripts, seven standalone reference apps, and a local observability stack. |
| `docs/`, `diagrams/` | Zensical pages and source diagrams. |
| `agloom-skills/`, `.github/` | Distributed Agloom skills, project-local development skills, and CI. |
| `scripts/` | Package, link, and diagram checks. |

## Entry points

- Library: `agloom.create_agent(AgentConfig(...))`. Public exports are in
  `src/agloom/__init__.py`; the factory is in `agent/factory.py`.
- Reference apps: backend entry points are in each app's `backend/` and
  selected by its container or Compose configuration. Each frontend has its
  own npm manifest and build.
- Documentation: `zensical.toml` controls navigation; `docs/index.md` is the
  landing page.

## Module boundaries

`agent/` and `_runtime.py` coordinate invocation. `analysis/` and `strategy/`
select execution, `compiler/` builds graphs from `topology/`, and `loop/`
manages work across iterations. `capabilities/` discovers and selects tools;
`policy/` decides which calls may execute. `integrations/`, `observability/`,
and `a2a.py` connect external components.

Engineering Evidence and Compliance has separate `changes` and `compliance`
areas. Project Engineering Studio has `product` and `evidence` areas, a
worker, and a separate browser service. The Workbench has `knowledge`,
`chatbot`, and `rca` areas. The other four apps demonstrate A2UI, AG-UI, OpenUI,
and OpenUI over AG-UI. See the [examples catalogue](../examples/index.md).

## Naming and organization

Python packages use lowercase names and underscores. Each reference app
keeps its backend tests and frontend source in its own directory. Change the
core library alongside an app only when the app change needs a library fix
or a new library contract.

## Evidence

- `src/agloom/__init__.py`, `src/agloom/agent/factory.py`, `examples/README.md`
- `examples/engineering_evidence_compliance/backend/app.py`,
  `examples/project_engineering_studio/compose.yaml`,
  `examples/enterprise_agent_workbench/backend/app.py`
- `zensical.toml`, `.github/workflows/ci.yml`
