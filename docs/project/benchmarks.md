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
| `compiles_cold`, `compiles_warm` | How many times the topology graph was compiled; DIRECT compiles none, and a reused agent compiles its graph once and caches it |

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
| `eight iterations` | `LoopPolicy(max_iterations=8, history_limit=4)`, completing on the eighth iteration |
| `bounded replan` | `LoopPolicy(max_iterations=2, allow_replan=True, max_replans=1)`, replanning once |
| `checkpointed` | The one-shot loop with an `InMemorySaver` checkpointer, on a new thread each run |
| `streamed` | The one-shot loop consumed through `Agent.stream` |
| `pause and resume` | A checkpointed loop that pauses for human intervention after its first iteration, then resumes with `Command(resume=...)` and completes |
| `16 concurrent` | 16 one-shot requests on one agent, through a pool of 8 threads |

Both scripts run each case once untimed first (the execution benchmark's warm
case and every loop case), then time it with `tracemalloc` running.

## Results

Each script was run five times with its default iteration count (20 timed
repetitions per execution case, 50 per loop case). Each run reports the median
of its repetitions; the tables show the median of the five runs, with the
lowest and highest run in brackets.

| Execution case | cold_ms | warm_ms | peak_kib |
| --- | ---: | ---: | ---: |
| `DIRECT` | 32.4 (29.7–34.0) | 17.0 (15.0–19.6) | 6,016.5 |
| `automatic` | 72.1 (60.6–76.8) | 29.2 (27.3–32.8) | 9,533.1 |
| `Planner` | 50.2 (44.2–62.4) | 21.3 (19.3–26.0) | 5,658.4 |
| `Supervisor` | 52.7 (45.0–53.2) | 24.1 (20.8–29.0) | 4,356.0 |
| `multiple workers` | 54.2 (51.5–60.2) | 21.0 (19.4–26.2) | 7,143.2 |
| `Hybrid` | 104.7 (99.7–115.5) | 35.1 (32.7–36.8) | 12,059.2 |
| `recursive` | 62.7 (62.2–69.3) | 30.8 (26.8–35.5) | 4,471.3 |

In every run, the cold cases compiled one graph per request (20) except
DIRECT (0), and every warm case compiled once.

| Loop case | median_ms | peak_kib |
| --- | ---: | ---: |
| `one-shot loop` | 13.7 (11.8–19.7) | 1,660.0 |
| `eight iterations` | 97.6 (88.5–125.4) | 20,456.4 |
| `bounded replan` | 26.8 (19.5–30.2) | 4,685.8 |
| `checkpointed` | 20.7 (18.0–24.3) | 6,648.6 |
| `streamed` | 15.1 (14.2–18.3) | 4,106.2 |
| `pause and resume` | 44.9 (42.1–46.1) | 13,595.7 |
| `16 concurrent` | 231.6 (213.6–398.1) | 24,629.0 |

Peak memory is the median of the five runs.

### Import time

`import agloom` in a fresh process takes 2,103 ms (1,918–2,199 ms over five
processes). Almost all of it is LangChain and LangGraph, which the runtime
needs. Heavier optional pieces load on first use instead: the OTLP gRPC
exporters when `TelemetryConfig.otlp_endpoint` is set, and the vector store
(with numpy) when a capability router ranks by embeddings.

- **Reuse agents.** Running requests on a reused agent (`warm_ms`) is
  consistently faster than creating an agent per request (`cold_ms`), so
  create agents once and share them.
- **Loops cost what they iterate.** The default one-shot loop adds no model
  calls; extra iterations, replans, and checkpoints add work in proportion.
- **`16 concurrent` is a batch.** Its time covers all 16 requests, not one.
- **Resuming is cheap.** A pause and resume costs about two one-shot runs: the
  resumed run restores its loop state and budget from the checkpoint.

## Environment

| | |
| --- | --- |
| CPU | Intel64 Family 6 Model 198 |
| OS | Windows 11 (10.0.26100) |
| Python | 3.14.4 |
| Packages | agloom 3.0.0, langgraph 1.2.25, langchain-core 1.9.0 |

These numbers come from one development machine, with `tracemalloc` slowing
every case. Absolute numbers vary between machines; compare cases with each
other, and measure on your own hardware before setting latency budgets.

## Reproduce

```bash
uv sync
uv run python benchmarks/benchmark_execution.py
uv run python benchmarks/benchmark_loop.py
```

Both scripts accept `--iterations` to change how many timed runs each case
gets (default 20 for execution, 50 for loops). Run them from the repository
root: they import the scripted chat model from `tests/helpers.py`.
