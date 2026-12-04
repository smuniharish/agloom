# Benchmarks

Agloom runs inside your agent's process, so its cost is the time and memory
it adds around the model calls. Two offline benchmarks measure that overhead
with a scripted chat model from the test suite: no network, no API key, and
no model latency, so the numbers show Agloom's own work only.

## What is measured

### Execution overhead

[`benchmarks/benchmark_execution.py`](https://github.com/smuniharish/agloom/blob/master/benchmarks/benchmark_execution.py)
runs one request in each execution mode and reports, per case:

| Column | Meaning |
| --- | --- |
| `cold_ms` | Median time to create the agent and run one request |
| `warm_ms` | Median time to run one request on an agent that is reused, the production pattern |
| `peak_kib` | Peak traced memory, the larger of the cold and warm runs |
| `compiles_cold`, `compiles_warm` | How many times a topology graph was compiled in the cold and warm runs |

| Case | Configuration |
| --- | --- |
| `DIRECT` | Automatic selection of a simple request, which runs DIRECT |
| `automatic` | Automatic selection of a request whose analysis asks for decomposition, which runs a topology |
| `Planner` | `TopologyConfig(pattern="planner")` |
| `Supervisor` | `TopologyConfig(pattern="supervisor")` with one worker |
| `multiple workers` | `TopologyConfig(pattern="blackboard")` with two workers |
| `Hybrid` | `TopologyConfig(pattern="hybrid", composition=["pipeline", "reflection"])` |
| `recursive` | `TopologyConfig(pattern="planner")` with `ExecutionLimits(max_depth=1, max_children=2)` |

### Loop Engineering overhead

[`benchmarks/benchmark_loop.py`](https://github.com/smuniharish/agloom/blob/master/benchmarks/benchmark_loop.py)
runs a one-stage Pipeline agent with `DefaultLoopEvaluator` and reports the
median time (`median_ms`) and peak traced memory (`peak_kib`) of each case:

| Case | What it runs |
| --- | --- |
| `one-shot loop` | The default `LoopPolicy()`: one iteration |
| `eight iterations` | `LoopPolicy(max_iterations=8, history_limit=3)`, completing on the eighth iteration |
| `bounded replan` | `LoopPolicy(max_iterations=2, allow_replan=True, max_replans=1)`, replanning once |
| `checkpointed` | The one-shot loop with an `InMemorySaver` checkpointer, on a new thread each run |
| `16 concurrent` | 16 one-shot requests on one agent, through a pool of 8 threads |

Both scripts run each case once untimed first (the execution benchmark's warm
case and every loop case), then time it with `tracemalloc` running.

## Results

One run of each script with its default iteration count (20 for execution, 50
for loops):

| Execution case | cold_ms | warm_ms | peak_kib | compiles_cold | compiles_warm |
| --- | ---: | ---: | ---: | ---: | ---: |
| `DIRECT` | 49.7 | 29.5 | 5,411.5 | 0 | 0 |
| `automatic` | 82.7 | 36.3 | 9,505.9 | 20 | 1 |
| `Planner` | 68.9 | 48.2 | 5,966.4 | 20 | 1 |
| `Supervisor` | 63.2 | 29.1 | 5,070.7 | 20 | 1 |
| `multiple workers` | 67.2 | 31.5 | 6,864.9 | 20 | 1 |
| `Hybrid` | 153.1 | 46.1 | 12,566.7 | 20 | 1 |
| `recursive` | 94.8 | 36.4 | 6,451.1 | 20 | 1 |

| Loop case | median_ms | peak_kib |
| --- | ---: | ---: |
| `one-shot loop` | 18.6 | 2,173.4 |
| `eight iterations` | 129.8 | 18,031.4 |
| `bounded replan` | 44.5 | 2,934.8 |
| `checkpointed` | 25.0 | 8,547.0 |
| `16 concurrent` | 364.1 | 22,866.8 |

- **Reuse agents.** A reused agent compiles each topology graph once
  (`compiles_warm` is 1), while creating an agent per request compiles it
  every time. DIRECT compiles no graph at all.
- **Loops cost what they iterate.** The default one-shot loop adds no model
  calls; extra iterations, replans, and checkpoints add work in proportion.
- **`16 concurrent` is a batch.** Its time covers all 16 requests, not one.

## Environment

| | |
| --- | --- |
| CPU | Intel64 Family 6 Model 198 |
| OS | Windows 11 (10.0.26100) |
| Python | 3.14.4 |
| Packages | agloom 3.0.0, langgraph 1.2.25, langchain-core 1.9.0 |

These are single runs on one development machine, with `tracemalloc` slowing
every case. Absolute numbers vary between machines and runs; compare cases
with each other, and measure on your own hardware before setting latency
budgets.

## Reproduce

```bash
uv sync
uv run python benchmarks/benchmark_execution.py
uv run python benchmarks/benchmark_loop.py
```

Both scripts accept `--iterations` to change how many timed runs each case
gets (default 20 for execution, 50 for loops). Run them from the repository
root: they import the scripted chat model from `tests/helpers.py`.
