# agloom-extend

The `agloom-extend` skill teaches a coding agent to extend Agloom itself
rather than configure it. It covers:

- a custom `Observer` that ships Agloom runtime events to a metrics, logging,
  audit, or tracing system Agloom does not bundle;
- a custom loop evaluator, loop observer, or loop controller for Loop
  Engineering with a checkable objective;
- a `CapabilityFilter` or `CapabilityRouter` that decides which tools a
  request may see;
- a custom `Strategy` or topology builder for the `ArchitectureCompiler`;
- testing and debugging such an extension: an observer that breaks or slows
  runs, a loop that never completes, or a filter that hides the wrong tools.

[:material-github: View on GitHub](https://github.com/smuniharish/agloom/tree/master/agloom-skills/skills/agloom-extend){ .md-button }
[:material-download: Install](install.md){ .md-button }

## When the agent uses it

The agent loads the skill when a task writes, tests, or debugs one of
Agloom's extension points. Building an application with `create_agent`,
writing policy rules, or configuring the bundled OpenTelemetry and Langfuse
observers belongs to the [agloom](agloom.md) skill instead.

## Extension points

Each extension is a small abstract base class or protocol, passed to
`create_agent` through `AgentConfig`. None of them needs a live model to test.

| Extension | Contract | Pass it as |
| --- | --- | --- |
| Telemetry sink | [`Observer`](../../api/observability.md#agloom.Observer) (`on_event`, optional `callback_handlers`, `flush`, `shutdown`) | `ObservabilityConfig(observers=[...])` |
| Objective check | [`LoopEvaluator`](../../api/loop.md#agloom.LoopEvaluator) (`evaluate`), optionally [`AsyncLoopEvaluator`](../../api/loop.md#agloom.AsyncLoopEvaluator) (`aevaluate`) | `LoopConfig(evaluator=...)` |
| Signal extraction | [`LoopObserver`](../../api/loop.md#agloom.LoopObserver) (`observe`) | `LoopConfig(observer=...)` |
| Next action | [`LoopController`](../../api/loop.md#agloom.LoopController) (`decide`) | `LoopConfig(controller=...)` |
| Tool visibility | [`CapabilityFilter`](../../api/capabilities.md#agloom.CapabilityFilter) (`allows`) inside `DefaultCapabilityRouter`, or a whole [`CapabilityRouter`](../../api/capabilities.md#agloom.CapabilityRouter) | `CapabilityConfig(router=...)` |
| Execution choice | [`Strategy`](../../api/models.md#agloom.Strategy) (`decide`) | `TopologyConfig(strategy=...)` |
| Topology graph | [`Topology`](../../api/models.md#agloom.Topology) (`name`, `build`) inside `ArchitectureCompiler(topologies=...)` | `TopologyConfig(compiler=...)` |

The skill steers the agent to the narrowest extension: a filter over a
router, an evaluator over a controller.

## Workflows

- **An observer.** Copy the observer template, replace its sink with the real
  exporter, keep `on_event` fast (it runs inline with the agent), buffer and
  send in `flush`, and release resources in `shutdown`. Run the template's
  tests and the extension check, then call `agent.close()`, which flushes
  and shuts the observers down, from the application's shutdown hook.
- **A loop component.** Copy the loop evaluator template, replace its
  required-facts check with the domain check (a validator, a schema, a test
  run), and let `DefaultLoopEvaluator` apply the rules. Run its tests and the
  extension check, which also drives a real loop to termination.
- **Routing, strategy, or topology.** Subclass `CapabilityFilter` for tool
  visibility, and pass it in a `DefaultCapabilityRouter` as
  `CapabilityConfig(router=...)`. For a strategy or a
  replacement topology builder, read the strategy reference first and test
  with the scripted chat model.

## What's inside

```text
agloom-extend/
├── SKILL.md                          # extension points, workflows, checklist, gotchas
├── references/
│   ├── observers.md                  # events, payloads, callback handlers, shipping
│   ├── loop-components.md            # observations, evaluations, decisions
│   ├── capability-routing.md         # filters, routers, ranking
│   └── strategy-and-topologies.md    # strategies, topology builders, the compiler
├── scripts/
│   └── check_extension.py            # checks an observer, loop evaluator, or capability filter
├── assets/
│   ├── observer_template.py          # an observer to copy
│   ├── test_observer.py              # the tests it must pass
│   ├── loop_evaluator_template.py    # a deterministic loop evaluator to copy
│   ├── test_loop_evaluator.py        # the tests it must pass
│   └── scripted_model.py             # a scripted chat model for offline tests
└── evals/                            # test tasks and trigger queries
```

## The extension check

`scripts/check_extension.py` loads an extension from a `module:factory`
reference and checks it against the promises Agloom relies on, without
pytest. It recognizes observers, loop evaluators, and capability filters.

| Option | Effect |
| --- | --- |
| `--path` | Add a directory to import the module from |
| `--json` | Print one JSON object for the agent to parse |

Exit codes are `0` when every promise holds, `1` when one is broken (the
output names it), and `2` when the factory can't be loaded or the extension
is unsupported.

## Rules the agent follows

- **Observe, never steer.** Observers and loop observers report; they never
  mutate events, results, or agent state, raise into the agent, or bypass the
  policy.
- **Test it.** Agloom logs and skips an observer that raises, so a broken
  observer fails silently.
- **Keep payloads clean.** Event payloads never contain prompts, tool
  arguments, or credentials; don't add them through
  `LangfuseObserver(event_metadata=...)` either.
- **Keep evaluators deterministic.** A resumed loop re-evaluates recorded
  observations.
- **A filter is not a security boundary.** A `CapabilityFilter` controls
  visibility only; execution is still governed by the `PolicyManager`.
