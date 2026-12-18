# Coding conventions

## Naming

Use `snake_case` for Python modules, functions, and parameters, `PascalCase`
for types, and a leading underscore for private helpers. Pair sync and async
entry points where the library supports both, as with `invoke` and `ainvoke`.

## Formatting and linting

Ruff uses an 88-column line length and targets Python 3.12. Core docstrings
use Google style. Pyrefly checks `src/`. Frontends type-check in their own build
commands; for an example of a strict configuration, see the Studio frontend.

## Imports and modules

Keep public imports aligned with the package's exported API. Some runtime
exports load lazily in `agloom.__init__`; a bare `import agloom` should not
load heavy runtime dependencies. Keep provider clients and other deployment
dependencies in the host or app layer.

## Errors and logging

Use the typed configuration, policy, and execution errors described in
[Errors](../concepts/errors.md). Keep a pause or unsuccessful loop distinct
from a completed invocation. Emit runtime events for observers instead of
embedding diagnostics in successful results.

## Tests and documentation

Use scripted models for offline tests, mark tests that require live services,
and keep public behavior aligned across tests, examples, docs, and the Agent
Skills. Add user-visible changes to the Unreleased changelog.

## Evidence

- `pyproject.toml`, `CONTRIBUTING.md`, `tests/helpers.py`,
  `src/agloom/__init__.py`, `src/agloom/errors.py`
- `examples/project_engineering_studio/frontend/tsconfig.json`,
  `examples/project_engineering_studio/frontend/package.json`
