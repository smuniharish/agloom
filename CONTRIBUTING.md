# Contributing to Agloom

Thank you for helping improve Agloom. This guide covers the development setup,
the checks every change must pass, the documentation and diagrams, and how
releases are made.

## Ground rules

- **One canonical API.** When an Agloom-owned API changes, migrate callers and
  docs to the typed request/config object. Keep only a warning-based adapter
  for legacy callers when compatibility is required; do not maintain a second
  implementation.
- **Build on the ecosystem.** Prefer what LangChain, LangGraph, and the
  integrated packages already provide over new abstractions.
- **No secrets in the repository.** Credentials come only from environment
  variables; `.env` is git-ignored.
- **Small, focused pull requests** with tests and a changelog entry in an
  `Unreleased` section at the top of [CHANGELOG.md](CHANGELOG.md).
- Keep ecosystem integration packages in the core dependency set. Extras are
  for optional adapters such as Langfuse and storage backends.

Report security issues privately as described in [SECURITY.md](SECURITY.md).

## Development setup

Agloom uses [uv](https://docs.astral.sh/uv/) and supports Python 3.12, 3.13,
and 3.14.

```bash
git clone https://github.com/smuniharish/agloom.git
cd agloom
uv sync            # installs the dev, docs, and examples dependency groups
```

If your network uses a custom certificate authority, add `--system-certs` to
uv commands. To test another Python version, run
`uv sync --python 3.14` (or `3.13`).

## Checks

Run these before opening a pull request.

| Check | Command |
|---|---|
| Lint | `uv run ruff check .` |
| Format | `uv run ruff format .` (add `--check` to verify without changing files) |
| Types | `uv run pyrefly check` |
| Tests | `uv run pytest` |
| Coverage | `uv run pytest --cov` (fails below 100% branch coverage) |
| Documentation | `uv run zensical build --strict`, then `uv run python scripts/check_site_links.py` |
| Package | `uv build`, `uvx twine check --strict dist/*`, then `uv run python scripts/check_dist.py` (inventory, archive integrity, metadata, and version consistency); install the wheel into a clean environment and run `scripts/check_installed.py <version>` with its interpreter from outside the repository |
| Dependency audit | `uv export --locked --all-extras --no-default-groups --no-emit-project --format requirements-txt -o requirements.txt`, then `uvx pip-audit --strict --disable-pip --require-hashes -r requirements.txt` |
| Agent Skills | `uv run pytest tests/test_skill.py --no-cov` |
| Reference-app dependency audit | See [Dependency security checks](#dependency-security-checks) |
| Dead-code analysis | `uv run --no-project --with vulture==2.16 python scripts/check_dead_code.py` |
| Diagrams | `python scripts/render_diagrams.py --check` |

### Dependency security checks

The CI workflow audits the root locked runtime graph and each reference
application independently. It uses `pip-audit --strict` against uv-exported,
hash-pinned Python requirements and `npm audit --audit-level=moderate` against
each frontend lockfile. Do not suppress advisories with `--no-audit`; address
them with compatible updates or document a time-bounded exception with its
tracking issue. Every maintained reference app must have a committed `uv.lock`;
every maintained npm package must have a committed `package-lock.json`.

### Release status

Keep the package version, changelog, security support table, and PyPI
development-status classifier consistent. An `Unreleased` changelog heading
and no corresponding published tag mean the next version is still in
development; use the Alpha classifier until a public prerelease exists. Move
to Beta only when that prerelease stage is actually published, and to
Production/Stable only after the stable release is published. Do not change
the package version just to adjust the classifier.

### Tests

- Unit tests use the scripted chat model in `tests/helpers.py`
  (`ScriptedChatModel`, `tool_call`, `analysis`) and never call a real model.
- Property-based tests use [Hypothesis](https://hypothesis.readthedocs.io/).
  Two settings profiles are registered: `dev` (the default, fast) and `ci`
  (more examples). Select one with `HYPOTHESIS_PROFILE`:

    ```bash
    HYPOTHESIS_PROFILE=ci uv run pytest
    ```

    In PowerShell: `$env:HYPOTHESIS_PROFILE = "ci"; uv run pytest`.

- Tests that need network access or a live model carry the `network` marker.
  Skip them with `uv run pytest -m "not network"`.
- Run tests with `LANGGRAPH_STRICT_MSGPACK=true` to catch checkpoint
  serialization problems early.

### Examples

The scripts in `examples/` run against a live, OpenAI-compatible model. Copy
`.env.example` to `.env`, set `EXPLABS_API_KEY`, `EXPLABS_BASE_URL`, and
`EXPLABS_MODEL`, then run an example with `uv run python examples/01_direct.py`.
Every example asserts facts about its result; keep it that way when you add
one. Each reference application under `examples/` has its own `pyproject.toml`,
lockfile, tests, and README.

## Documentation

The documentation is built with [Zensical](https://zensical.org/) and published on
[Read the Docs](https://agloom.readthedocs.io/).

```bash
uv run zensical serve                          # live preview at http://127.0.0.1:8000
uv run zensical build --strict                 # the build Read the Docs runs; warnings fail it
uv run python scripts/check_site_links.py      # every internal link and anchor in site/ resolves
```

- Pages live in `docs/`; the navigation and theme are in `zensical.toml`.
- The API reference is generated from docstrings (Google style) of the
  public names exported by `agloom`.
- Prefer including tested example files with snippets
  (`--8<-- "examples/<file>.py"`) over long inline code, and run every inline
  snippet a reader might copy.
- Link to API objects with cross-references such as
  `` [`PolicyManager`][agloom.PolicyManager] ``.

## Diagrams

Diagram sources are Mermaid files in `diagrams/<name>.mmd`, rendered to
`docs/assets/diagrams/<name>-light.png` and `<name>-dark.png`. Pages embed both
variants:

```markdown
![Architecture](../assets/diagrams/architecture-light.png#only-light)
![Architecture](../assets/diagrams/architecture-dark.png#only-dark)
```

Rendering needs Node.js 22.13 or later (it runs the pinned
`@mermaid-js/mermaid-cli` through `npx`):

```bash
python scripts/render_diagrams.py                      # render every diagram
python scripts/render_diagrams.py --only architecture  # render selected diagrams
python scripts/render_diagrams.py --check              # verify renders are current
```

Commit the sources and the rendered PNGs together.

## Agent Skills

The Agent Skills in `agloom-skills/skills/` teach coding agents to use
(`agloom`) and extend (`agloom-extend`) Agloom. Update them in the same pull
request whenever public behavior changes, keep `metadata.version` equal to the
package version, and keep `REQUIRED` in `agloom/scripts/verify_setup.py` equal
to the core dependency ranges. `tests/test_skill.py` enforces all three; see
[agloom-skills/validation/README.md](agloom-skills/validation/README.md).

## Releases

Releases follow Semantic Versioning and are published by the maintainer.
Every pull request adds its changes to the `Unreleased` section of
[CHANGELOG.md](CHANGELOG.md); a release renames that section to the new version
and sets the same version in `pyproject.toml`. The repository has no automated
publishing workflow: CI (`.github/workflows/ci.yml`) runs the checks above on
every push and pull request, and a published version is never replaced; fixes
ship as a new patch version.
