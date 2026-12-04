# Contributing

Contributions are welcome. The full guide, including the release process for
maintainers, is
[CONTRIBUTING.md](https://github.com/smuniharish/agloom/blob/master/CONTRIBUTING.md)
in the repository. Report security issues privately as described in
[Security](../security.md#reporting-a-vulnerability).

## Set up

Agloom uses [uv](https://docs.astral.sh/uv/) and supports Python 3.12, 3.13,
and 3.14.

```bash
git clone https://github.com/smuniharish/agloom.git
cd agloom
uv sync            # installs the dev, docs, and examples dependency groups
```

If your network uses a custom certificate authority, add `--system-certs` to
uv commands. To test another Python version, run `uv sync --python 3.14` (or
`3.13`).

## Check a change

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run pyrefly check
uv run pytest --cov                            # fails below 100% branch coverage
uv run zensical build --strict
uv run python scripts/check_site_links.py
uv run pytest tests/test_skill.py --no-cov     # the Agent Skills
python scripts/render_diagrams.py --check      # rendered diagrams are current
```

See [Testing](testing.md) for the test layout, property-based tests, and the
tests that need a live model.

## Guidelines

- **One version, one API.** Agloom keeps no compatibility shims or parallel
  APIs. When behavior changes, change it everywhere: code, tests,
  documentation, examples, the Agent Skills, and the changelog.
- **Build on the ecosystem.** Prefer what LangChain, LangGraph, and the
  integrated packages already provide over new abstractions.
- **No secrets in the repository.** Credentials come only from environment
  variables; `.env` is git-ignored.
- **Small, focused pull requests**, with tests and a changelog entry in an
  `Unreleased` section at the top of `CHANGELOG.md`.

## Documentation

The documentation is built with [Zensical](https://zensical.org/) and
published on [Read the Docs](https://agloom.readthedocs.io/).

```bash
uv run zensical serve                          # live preview at http://127.0.0.1:8000
uv run zensical build --strict                 # warnings fail the build
uv run python scripts/check_site_links.py      # every internal link and anchor in site/ resolves
```

- Pages live in `docs/`; the navigation and theme are in `zensical.toml`.
- The API reference is generated from the Google-style docstrings of the
  public names exported by `agloom`.
- Prefer including tested example files (`--8<-- "examples/<file>.py"`) over
  long inline code, and run every inline snippet a reader might copy.

Diagram sources are Mermaid files in `diagrams/<name>.mmd`, rendered to light
and dark PNGs in `docs/assets/diagrams/` by `python scripts/render_diagrams.py`
(Node.js 22.13 or later). Commit the sources and the rendered images together.

## Agent Skills

The [Agent Skills](../agent-skills/index.md) in `agloom-skills/skills/` are
updated in the same pull request whenever public behavior changes. Keep
`metadata.version` equal to the package version, and `REQUIRED` in
`agloom/scripts/verify_setup.py` equal to the core dependency ranges;
`tests/test_skill.py` enforces both. See [Evaluation](../agent-skills/evaluation.md).
