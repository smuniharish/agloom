# Contributing

Contributions are welcome: bug reports, documentation fixes, examples, and
code. This page summarizes how to set up a development environment and the
checks a change must pass. The full guide is
[CONTRIBUTING.md](https://github.com/smuniharish/agloom/blob/master/CONTRIBUTING.md)
in the repository. Report security issues privately as described in
[Security](security.md#reporting-a-vulnerability).

## Set up

Agloom uses [uv](https://docs.astral.sh/uv/) and supports Python 3.12, 3.13,
and 3.14.

```bash
git clone https://github.com/smuniharish/agloom.git
cd agloom
uv sync            # installs the dev, docs, and examples dependency groups
```

If your network uses a custom certificate authority, add `--system-certs` to
uv commands.

## Checks

Run these before opening a pull request; CI runs the same checks.

| Check | Command |
|---|---|
| Lint | `uv run ruff check src tests examples benchmarks scripts` |
| Format | `uv run ruff format --check src tests examples benchmarks scripts` |
| Types | `uv run pyrefly check` |
| Tests and coverage | `uv run pytest --cov` (fails below 100% branch coverage) |
| Package | `uv build`, `uvx twine check --strict dist/*`, then `uv run python scripts/check_dist.py` (inventory, archive integrity, metadata, and version consistency); install the wheel into a clean environment and run `scripts/check_installed.py <version>` with its interpreter from outside the repository |
| Dependency audit | `uv export --locked --all-extras --no-default-groups --no-emit-project --format requirements-txt -o requirements.txt`, then `uvx pip-audit --strict --disable-pip --require-hashes -r requirements.txt` |
| Documentation | `uv run zensical build --strict`, then `uv run python scripts/check_site_links.py` |
| Diagrams | `python scripts/render_diagrams.py --check` |

CI pins the uv version, and `pyproject.toml` requires uv 0.13.x.

Unit tests use a scripted chat model and never call a real model. Tests that
need network access or a live model carry the `network` marker; skip them with
`uv run pytest -m "not network"`.

## Guidelines

- Keep pull requests small and focused, with tests and a changelog entry in
  the `Unreleased` section of `CHANGELOG.md`.
- When public behavior changes, update the code, tests, documentation,
  examples, and [Agent Skills](../integrations/agent-skills/index.md) together.
- Never commit credentials; they come only from environment variables, and
  `.env` is git-ignored.

## Repository settings for maintainers

Branch protection lives in the GitHub repository settings, not in source.
Protect `master` with a ruleset that:

- requires a pull request before merging, with conversation resolution;
- requires every CI job to pass and the branch to be up to date;
- blocks force pushes and branch deletion;
- restricts direct pushes to repository administrators.

Releases are cut only by the maintainer: move the `Unreleased` changelog
entries under the new version, tag it, and publish from that tag.
