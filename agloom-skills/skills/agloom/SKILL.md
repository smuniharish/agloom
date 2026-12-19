---
name: agloom
description: >-
  Use this skill when building, configuring, debugging, or testing a Python
  application that uses Agloom's create_agent on LangChain and LangGraph:
  automatic or explicit execution selection (DIRECT, ReAct, Supervisor,
  Pipeline, Planner, Reflection, Swarm, Blackboard, Hybrid), bounded
  recursion, capability routing and MCP servers, agentbarrier Policy Manager
  rules and approvals, Loop Engineering, checkpointing and resume, streaming,
  structured output, serving or calling agents over A2A, and OpenTelemetry,
  Prometheus, or Langfuse observability. Also use it when an Agloom agent pauses, denies a tool, loops too long, or fails. Do not
  use it to write a custom observer, loop evaluator, or capability filter
  (use agloom-extend), or for plain LangChain or LangGraph code that does not
  use Agloom.
license: Apache-2.0
compatibility: >-
  Python 3.12 or newer. Installs agloom 3.x from PyPI; Langfuse needs
  agloom[langfuse], PostgreSQL or SQLite checkpoints need agloom[postgres]
  or agloom[sqlite]. scripts/verify_setup.py runs
  offline in the project's Python environment.
metadata:
  version: "3.0.0"
  documentation: "https://agloom.readthedocs.io"
---

# Agloom

Agloom provides adaptive execution and orchestration for autonomous AI agents.
One `create_agent()` call returns an agent that analyzes each task, answers
simple requests directly, and runs complex work through one of eight
topologies. The agent is a standard LangChain `Runnable`. The application owns
models, credentials, tools, persistence, and deployment.

## Workflow

Copy this checklist and keep it current:

```text
- [ ] 1. verify_setup.py passes
- [ ] 2. The create_agent() call and its execution mode are understood
- [ ] 3. Tools are governed by a PolicyManager with explicit rules
- [ ] 4. Persistence, loops, and observers configured as the task needs
- [ ] 5. Behavior proven with a scripted model or the policy test template
- [ ] 6. Project tests and verify_setup.py pass again
```

1. From the project's Python environment, run this skill's setup check:
   `python scripts/verify_setup.py`. Fix every `FAIL` line first. It checks
   the Python version, the agloom release, every core dependency range, and
   a ReAct run, a policy decision, and a loop with a scripted model. Add
   `--json` for one JSON object.
2. Read the application's `AgentConfig` and note `model`, `tools`,
   `topology`, `limits`, `policy`, `checkpoint`, and `loop`. Start new
   work from the closest runnable example in the
   [examples directory](https://github.com/smuniharish/agloom/tree/master/examples).

   ```python
   from agloom import AgentConfig, create_agent

   agent = create_agent(AgentConfig(model=model, tools=[search_orders]))
   answer = agent.invoke("Which orders shipped late this week?")
   print(answer.text)
   ```

3. Put every tool behind a `PolicyManager`. The default effect is deny, so
   every tool needs an allowing rule; declare side-effecting tools
   consequential so they run at most once per business key and replay their
   result (make the downstream call idempotent on the same key):

   ```python
   from agentbarrier.runtime import (
       ArgumentCondition,
       ConditionOperator,
       PolicyEffect,
       PolicyRule,
       RuntimePolicy,
       SQLiteRuntimeStore,
   )
   from agloom import CheckpointConfig, PolicyManager

   policy = PolicyManager(
       policy=RuntimePolicy(
           version="support-v1",
           rules=(
               PolicyRule(
                   "review large refunds",
                   PolicyEffect.REQUIRE_APPROVAL,
                   tool="refund",
                   conditions=(ArgumentCondition("amount", ConditionOperator.GT, 100),),
               ),
               PolicyRule("allow refunds", PolicyEffect.ALLOW, tool="refund"),
               PolicyRule("allow lookups", PolicyEffect.ALLOW, tool="lookup_*"),
           ),
       ),
       store=SQLiteRuntimeStore("agentbarrier.db"),
       consequential={"refund": "request_id"},
   )
   agent = create_agent(
       AgentConfig(
           model=model,
           tools=[refund, lookup_order],
           policy=policy,
           checkpoint=CheckpointConfig(checkpointer=saver, authorizer=owns_thread),
       )
   )
   ```

4. Add only what the task needs: `CheckpointConfig(checkpointer=...,
   authorizer=...)` for memory, approvals, and resume;
   `LoopConfig(policy=LoopPolicy(...))` to iterate toward an objective;
   `ObservabilityConfig(observers=[...])` for telemetry.
5. Prove the behavior offline. Copy `assets/test_policy_rules.py` into the
   project's tests and replace its tools and policy with the application's;
   test agents with a scripted LangChain chat model rather than live calls.
6. Run the project's formatter, linter, type checker, and tests, then
   `python scripts/verify_setup.py` again. Do not report the task done until
   this second run passes.

## Choose how it executes

All of these are `TopologyConfig` fields, passed as `AgentConfig(topology=...)`,
except `limits`, which is a top-level `AgentConfig` field.

| Requirement | Configuration |
|---|---|
| Let Agloom decide | Omit `pattern`. One structured analysis call picks DIRECT or a topology. |
| Always one topology | `pattern="planner"`. Skips analysis. |
| Choose among a few | `pattern=["planner", "supervisor"]`, an allow-list (not a composition); DIRECT is not used. |
| Combine topologies | `pattern="hybrid", composition=["react", "reflection"]`, two to four children. |
| Named specialists | `workers=[WorkerSpec(name=..., description=...)]` for Supervisor, Swarm, Blackboard. |
| Fixed stages | `stages=[PipelineStage(name=..., instruction=...)]` for Pipeline. |
| Recursive subtasks | `limits=ExecutionLimits(max_depth=1)`. Planner steps then run as child executions. |

DIRECT is an execution mode, not a topology. Every topology runs its workers
and steps as tool-capable LangChain agents with the routed tools and the
middleware stack.

## Read more only when needed

| Task | Read |
| --- | --- |
| Choosing a topology, node names for breakpoints | [references/topologies.md](references/topologies.md) |
| Policy rules, approvals, consequential tools, reconciliation, MCP policies | [references/policy-manager.md](references/policy-manager.md) |
| Iterating with `LoopPolicy`, evaluators, feedback, refresh | [references/loop-engineering.md](references/loop-engineering.md) |
| MCP servers, ContextSage, BehaviorWeave, feedback, refresh, agxai, persistence, observers | [references/integrations.md](references/integrations.md) |
| Serving or calling agents over A2A, OpenTelemetry spans and metrics | [references/a2a.md](references/a2a.md) |
| Exact arguments, methods, events, and errors | [references/api.md](references/api.md) |
| An error, a pause, a denied or missing tool, a loop that won't stop | [references/troubleshooting.md](references/troubleshooting.md) |

## Rules

- **Build on LangChain and LangGraph.** Use their models, tools, middleware,
  checkpointers, interrupts, and commands. Do not build parallel versions of
  them or of Agloom features.
- **Never bypass the policy.** Do not call governed tools directly; use
  `agent.execute_capability(CapabilityExecutionRequest(name=name, input=input))`, which enforces the same policy.
  Never weaken a rule to make a test pass.
- **Let failures surface.** Agloom never silently falls back to DIRECT. Do not
  catch `AgloomError` just to hide it.
- **Keep secrets out of code.** Credentials come from the environment or a
  secret store. Import only from the `agloom` package root, never private
  modules.

## Gotchas

- Text or message-list input returns an `AIMessage`; mapping input returns a
  mapping with `messages`.
- Agents with `CapabilityConfig(mcp=...)`, `feedback=`, or `refresh=` are async only: their sync
  `invoke`, `invoke_loop`, `stream`, and `resume` raise `ConfigurationError`.
- Register MCP servers with `RegisterServerRequest(...,
  refresh=RefreshPolicy(on_register=True))`, or no MCP capabilities are
  discovered.
- A tool the policy denies for every call is never offered, and
  `execute_capability` reports it as not registered.
- A checkpointer requires `CheckpointConfig(authorizer=...)`, a
  `(thread_id) -> bool` callable. A pause
  raises `ExecutionPaused`; `agent.resume(ResumeRequest(config=config, value=value))` answers it.
  Completed tools and loop iterations are not repeated.
- Loops are off by default. With more than one iteration and no custom
  evaluator, `ModelLoopEvaluator` makes one structured call per iteration;
  `DefaultLoopEvaluator` completes only on explicit signals.
- `LangfuseObserver` needs `pip install "agloom[langfuse]"`; without it,
  creating one raises `ConfigurationError`.
- A2A handlers reject unauthenticated callers. Mount them behind
  authentication middleware, pass `A2AUser` in in-process contexts, or set
  `allow_anonymous=True` only for trusted private deployments.
- `CheckpointConfig(interrupt_before=..., interrupt_after=...)` needs a
  checkpointer and exactly one explicit `TopologyConfig(pattern=...)`.

Full documentation: <https://agloom.readthedocs.io/en/latest/>
