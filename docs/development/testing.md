# Testing

The default test run needs no services, no network, and no API keys: every
model call goes to a scripted chat model. Tests that need a live model are
marked and opt-in.

## Everyday commands

```bash
uv sync
uv run pytest -p no:cacheprovider          # the full offline suite
uv run pytest --cov                        # with branch coverage; fails below 100%
uv run ruff check src tests                # lint
uv run ruff format --check src tests       # formatting
uv run pyrefly check                       # type checking
```

`-p no:cacheprovider` keeps pytest from writing a `.pytest_cache` directory.
Coverage measures branches of the `agloom` package, and the gate is
`fail_under = 100` in `pyproject.toml`.

Deprecation warnings are errors: pytest runs with
`error::DeprecationWarning` and `error::PendingDeprecationWarning`, so a new
deprecation from Agloom or a dependency fails the suite until it is fixed.
Every test has a 120-second timeout.

## Layout

All tests live in `tests/`, one file per area:

| File | Covers |
| --- | --- |
| `helpers.py` | `ScriptedChatModel`, `tool_call`, `analysis`, and the other shared test helpers |
| `conftest.py` | Shared fixtures (a scripted model factory, an `InMemorySaver`, an agentbarrier SQLite store, an event recorder) and the Hypothesis profiles |
| `test_agent.py`, `test_models.py` | `create_agent`, the `Agent` runnable, and the configuration models |
| `test_analysis.py`, `test_strategy.py`, `test_topologies.py` | Task analysis, execution selection, and the eight topologies |
| `test_capabilities.py`, `test_mcp.py` | The capability catalog, routing, and MCP |
| `test_policy.py`, `test_policy_properties.py` | Policies, approvals, exactly-once tools, and property-based policy tests |
| `test_loop.py` | Loop Engineering |
| `test_observability.py`, `test_opentelemetry.py` | Observers, events, metrics, and OpenTelemetry spans |
| `test_a2a.py` | A2A serving, authentication, in-process dispatch, and remote calls |
| `test_integrations.py`, `test_ecosystem.py` | Middleware and the ecosystem packages |
| `test_internals.py` | Internal helpers |
| `test_examples.py` | The scripts in `examples/`: offline structure checks, and live runs with the `network` marker |
| `test_skill.py` | The Agent Skills; see [Evaluation](../agent-skills/evaluation.md) |

To write tests for your own agents with the same approach, see
[Testing agents](../guide/how-to/testing.md).

## Property-based tests

[Hypothesis](https://hypothesis.readthedocs.io/) checks invariants over
generated inputs. Two profiles are registered in `tests/conftest.py`:

| Profile | Use |
| --- | --- |
| `dev` | The default: 60 examples per test, no deadline |
| `ci` | 400 examples per test, no deadline, failing examples printed for reproduction |

```bash
HYPOTHESIS_PROFILE=ci uv run pytest
```

In PowerShell: `$env:HYPOTHESIS_PROFILE = "ci"; uv run pytest`.

## Checkpoint serialization

Run the suite with `LANGGRAPH_STRICT_MSGPACK=true` to catch checkpoint
serialization problems early. Checkpoints contain only JSON-compatible values
and LangChain messages, so they work with LangGraph's strict serialization.

## Live examples

Tests that need network access or a live model carry the `network` marker,
the only marker the suite defines. Skip them explicitly with
`uv run pytest -m "not network"`, or run only them:

```bash
cp .env.example .env    # then set EXPLABS_API_KEY, EXPLABS_BASE_URL, EXPLABS_MODEL
uv run pytest -m network
```

The live tests run every script in `examples/` as a subprocess against the
OpenAI-compatible model configured by the `EXPLABS_*` variables, from the
environment or `.env`. The PostgreSQL examples also need `AGLOOM_POSTGRES_URL`.
Every example asserts facts about its result, so a passing run is an
end-to-end check of each feature. See [Examples](../examples/index.md).

## Benchmarks

`benchmarks/benchmark_execution.py` and `benchmarks/benchmark_loop.py`
measure Agloom's own overhead offline, with the scripted chat model:

```bash
uv run python benchmarks/benchmark_execution.py
uv run python benchmarks/benchmark_loop.py
```

See [Benchmarks](../benchmarks.md) for what each case measures and sample
results.

## Documentation

```bash
uv run zensical build --strict              # fails on broken links and references
uv run python scripts/check_site_links.py   # every internal link and anchor in site/ resolves
python scripts/render_diagrams.py --check   # rendered diagrams match their sources
```
