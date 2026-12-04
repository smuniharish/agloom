---
name: agloom-extend
description: >-
  Use this skill when extending Agloom itself rather than configuring it:
  writing a custom Observer that ships Agloom runtime events to a metrics,
  logging, audit, or tracing system Agloom does not bundle; a custom loop
  evaluator, loop observer, or loop controller for Loop Engineering with a
  checkable objective; a CapabilityFilter or CapabilityRouter that decides
  which tools a request may see; or a custom Strategy or topology builder for
  the ArchitectureCompiler. Also use it to test or debug such an extension:
  an observer that breaks or slows runs, a loop that never completes, or a
  filter that hides the wrong tools. Do not use it to build an application
  with create_agent, write policy rules, or configure the bundled OpenTelemetry
  and Langfuse observers; the agloom skill covers those.
license: Apache-2.0
compatibility: >-
  Python 3.12 or newer with agloom 3.x installed (pip install agloom). The
  templates and scripts run offline with a scripted chat model; no API key is
  needed.
metadata:
  version: "3.0.0"
  documentation: "https://agloom.readthedocs.io/en/latest/guide/concepts/"
---

# Extending Agloom

Agloom's extension points are small abstract base classes and protocols,
passed to `create_agent()` through `AgentConfig`. None of them needs a live model to test:

| Extension | Contract | Pass it as |
|---|---|---|
| Telemetry sink | `Observer` (`on_event`, optional `callback_handlers`, `flush`, `shutdown`) | `ObservabilityConfig(observers=[...])` |
| Objective check | `LoopEvaluator` (`evaluate`), optionally `AsyncLoopEvaluator` (`aevaluate`) | `LoopConfig(evaluator=...)` |
| Signal extraction | `LoopObserver` (`observe`) | `LoopConfig(observer=...)` |
| Next action | `LoopController` (`decide`) | `LoopConfig(controller=...)` |
| Tool visibility | `CapabilityFilter` (`allows`) inside `DefaultCapabilityRouter`, or a whole `CapabilityRouter` | `CapabilityConfig(router=...)` |
| Execution choice | `Strategy` (`decide`) | `TopologyConfig(strategy=...)` |
| Topology graph | `Topology` (`name`, `build`) inside `ArchitectureCompiler(topologies=...)` | `TopologyConfig(compiler=...)` |

Pick the workflow that matches the task. Prefer the narrowest extension: a
filter over a router, an evaluator over a controller.

## Workflow: an observer

1. Copy `assets/observer_template.py` into the project and replace the sink
   with the real exporter. Keep `on_event` fast: it runs inline with the
   agent. Buffer and send in `flush`; release resources in `shutdown`.
2. Copy `assets/test_observer.py` and `assets/scripted_model.py` next to
   the project's tests and run them until they pass.
3. Run `python scripts/check_extension.py module:factory` from the project
   root. Fix the first broken promise and repeat until all hold.
4. Pass it with `ObservabilityConfig(observers=[MyObserver(...)])` and call `agent.close()`,
   which flushes and shuts the observers down, from the application's shutdown
   hook.

Read [references/observers.md](references/observers.md) for the event
catalog, payloads, and LangChain callback handlers.

## Workflow: a loop component

1. Copy `assets/loop_evaluator_template.py`. Replace the required-facts check
   with the domain check (a validator, a schema, a test run). Report
   `objective_progress` and `feedback` on the observation and let
   `DefaultLoopEvaluator` apply the rules.
2. Copy `assets/test_loop_evaluator.py` and run it until it passes.
3. Run `python scripts/check_extension.py module:factory`; it also drives a
   real loop to termination with a scripted model.
4. Pass it with `LoopConfig(evaluator=..., policy=LoopPolicy(max_iterations=...))`.
   Replace the loop `observer` or `controller` only when the evaluator
   cannot express the need.

Read [references/loop-components.md](references/loop-components.md) for the
observation and evaluation fields, and the controller contract.

## Workflow: capability routing, strategy, or topology

1. For tool visibility, subclass `CapabilityFilter` and pass
   `CapabilityConfig(router=DefaultCapabilityRouter(capability_filter=MyFilter()))`.
   Check it with `scripts/check_extension.py`. Read
   [references/capability-routing.md](references/capability-routing.md).
2. For execution choice or a replacement topology builder, read
   [references/strategy-and-topologies.md](references/strategy-and-topologies.md)
   first; test them with the scripted model in `assets/scripted_model.py`.

## Checklist before you finish

- [ ] The extension never changes a run's result, raises into the agent, or bypasses the policy.
- [ ] `scripts/check_extension.py` reports that every promise holds (observers, evaluators, filters).
- [ ] The extension's tests run offline with `assets/scripted_model.py`.
- [ ] The project's own tests pass.

## Gotchas

- **Observe, never steer.** Observers and loop observers report; they must not
  mutate events, results, or agent state.
- Agloom logs and skips an observer that raises, so a broken observer fails
  silently. Test it; don't rely on errors surfacing.
- Event payloads never contain prompts, tool arguments, or credentials. Do not
  add them through `LangfuseObserver(event_metadata=...)` either.
- `DefaultLoopEvaluator` completes only on explicit signals:
  `objective_complete`, `validation_passed`, or `objective_progress == 1.0`.
  An evaluator that never sets one runs until the budget ends.
- Evaluators must be deterministic for the same inputs: a resumed loop
  re-evaluates recorded observations.
- With a custom `LoopConfig(observer=...)` and no evaluator, Agloom uses
  `DefaultLoopEvaluator`, not the model evaluator.
- A `CapabilityFilter` controls visibility only. Execution is still governed
  by the `PolicyManager`; never use a filter as a security boundary alone.
- A replacement topology builder must report the same `TopologyName` it is
  registered under, or `ArchitectureCompiler` raises `ConfigurationError`.

## Files

- `assets/observer_template.py` and `assets/test_observer.py`: an observer
  to copy, and the tests it must pass.
- `assets/loop_evaluator_template.py` and `assets/test_loop_evaluator.py`: a
  deterministic evaluator to copy, and its tests.
- `assets/scripted_model.py`: a scripted LangChain chat model for offline
  tests of any extension.
- `scripts/check_extension.py`: checks an observer, loop evaluator, or
  capability filter without pytest. `--path` adds an import directory;
  `--json` prints one object. Exit codes are 0 (all promises hold), 1 (a
  promise broken), and 2 (factory not loadable or unsupported).
- [references/observers.md](references/observers.md): events, payloads,
  callback handlers, shipping.
- [references/loop-components.md](references/loop-components.md):
  observations, evaluations, decisions.
- [references/capability-routing.md](references/capability-routing.md):
  filters, routers, ranking.
- [references/strategy-and-topologies.md](references/strategy-and-topologies.md):
  strategies, topology builders, the compiler.
