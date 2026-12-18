# Testing and quality gates

## Test stack and commands

Use `uv run pytest -m "not network"` for core tests without external services.
Use `uv run ruff check .`, `uv run pyrefly check`, and
`uv run zensical build --strict` for linting, types, and docs. Run
`uv run python scripts/check_site_links.py` after the docs build.

## Test layout

Library and packaging tests live in the root `tests/` directory. Every
reference app keeps its backend tests next to its own project manifest.
Frontend tests, where present, are run through that frontend's npm scripts.

## Test scope matrix

| Scope | Where and how |
| --- | --- |
| Core runtime | Root `tests/` covers topologies, policy, routing, loops, observability, and recovery. |
| Examples | `tests/test_examples.py` checks numbered scripts; some need a model, PostgreSQL, or Podman. |
| Reference app backends | Run pytest from the app directory. CI supplies a disposable PostgreSQL service to Compliance and Studio for persistence coverage. |
| Reference app frontends | Use `npm test` where supplied and `npm run build` in each app's frontend. |
| Package and docs | CI builds and checks wheel and sdist contents, installs the wheel in a clean environment, builds docs in strict mode, checks links, and compares rendered diagrams. |

## Test doubles and isolation

Core tests use `ScriptedChatModel` and helpers in `tests/helpers.py`. The
numbered examples can use the scripted `DemoModel` in `examples/_offline.py`.
Hypothesis has separate `dev` and `ci` profiles. Keep external model tests
opt-in and use disposable services for persistence tests.

## Coverage and quality signals

Root pytest treats deprecation warnings as errors with specific exceptions.
The coverage configuration enables branch measurement and requires 100%
overall coverage. CI tests Python 3.12 through 3.14, audits locked core
runtime dependencies, and runs the individual app build and test jobs.

## Evidence

- `pyproject.toml`, `CONTRIBUTING.md`, `.github/workflows/ci.yml`
- `tests/helpers.py`, `tests/conftest.py`, `tests/test_examples.py`,
  `examples/_offline.py`, `examples/a2ui_support_desk/frontend/package.json`
- `scripts/check_dist.py`, `scripts/check_site_links.py`
