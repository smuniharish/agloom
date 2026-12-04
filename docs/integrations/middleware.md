# LangChain middleware

Agloom accepts standard LangChain `AgentMiddleware` with
`AgentConfig(middleware=[...])`; there are no Agloom-specific adapters to
learn. This page covers what middleware wraps, tools that middleware
contributes, the BehaviorWeave and ContextSage integrations, and how to
compose middleware.

![Middleware pipeline](../assets/diagrams/middleware-pipeline-light.png#only-light)
![Middleware pipeline](../assets/diagrams/middleware-pipeline-dark.png#only-dark)

## What middleware wraps

The same middleware instances apply to every tool-capable agent in every
topology: the ReAct agent, every Supervisor and Swarm worker, every Pipeline
stage, every Planner step, the Reflection drafter and reviser, every
Blackboard contributor, and every Hybrid child. Agloom adds two guarantees
around your middleware:

- **The policy has the last word.** When a
  [`PolicyManager`](../api/policy.md#agloom.PolicyManager) is configured, it
  judges every tool call after your middleware has run, with the final
  arguments. A middleware that retries tool calls, such as LangChain's
  `ToolRetryMiddleware`, goes through the policy on every attempt, and
  completed consequential actions are replayed instead of executed twice.
- **Routing still applies.** The model is offered only the tools routed for
  the request, and calls to tools that were not offered are denied; see
  [Tools and capabilities](../concepts/capabilities.md#routing).

!!! note "Answers and internal decisions"

    DIRECT offers the model no tools, but when middleware is configured, the
    DIRECT answer is produced by a tool-less agent turn with your middleware.
    Final answers written by Supervisor, Planner, Blackboard, and Swarm
    synthesis steps are produced the same way, so output-side middleware such
    as PII redaction covers every answer. Agloom's own structured decisions
    (task analysis, supervisor routing, planning, reviews, and loop
    assessments) call the model directly and are not wrapped.

## Tools contributed by middleware

Middleware can contribute tools through `AgentMiddleware.tools`, for example
`write_todos` from LangChain's `TodoListMiddleware`. Agloom registers them as
capabilities with provider `middleware`:

- they are routed per request and shown to task analysis like your own tools;
- they are hidden when the policy denies them for every call;
- they can be declared consequential in the
  [`PolicyManager`](../api/policy.md#agloom.PolicyManager), with an
  idempotency key.

With a `PolicyManager`, middleware tools are governed like any other tool.
agentbarrier denies whatever no rule matches, so add allow rules for the
middleware tools the model should use:

```python
PolicyRule("allow planning", PolicyEffect.ALLOW, tool="write_todos")
```

## BehaviorWeave

[BehaviorWeave](https://pypi.org/project/behaviorweave/) detects behavioral
patterns, such as repeated identical tool calls, failure streaks, and
oscillation, and returns interventions. Its LangChain integration,
`BehaviorWeaveMiddleware`:

- records every tool call with a deterministic argument fingerprint and its
  outcome;
- blocks `stop` and `pause` decisions before the tool runs, and returns
  guidance the model can act on as the tool result;
- is idempotent on redelivery, keyed by tool-call ids, so LangGraph replays
  and resumes neither double-count calls nor lose decisions.

[`behavior_signals`](../api/loop.md#agloom.behavior_signals) is an
`on_decision` hook that feeds actionable decisions into
[Loop Engineering](../concepts/loop-engineering.md): `stop` stops the loop,
`pause` waits, `human_review` and `escalate` request human intervention,
`retry` retries, and `redirect` replans, all still bounded by the
`LoopPolicy`.

```python
from behaviorweave import BehaviorEngine, InterventionType
from behaviorweave import PolicyRule as BehaviorRule
from behaviorweave.integrations.langchain import BehaviorWeaveMiddleware

from agloom import AgentConfig, LoopConfig, LoopPolicy, behavior_signals, create_agent

engine = BehaviorEngine(
    policies=[
        BehaviorRule(
            policy_id="no-repeated-lookups",
            pattern_id="repeated_tool_call",
            threshold=3,
            intervention=InterventionType.STOP,
            message="Stop repeating the same lookup and answer with what you have.",
        )
    ]
)
agent = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        middleware=[
            BehaviorWeaveMiddleware(
                engine, on_decision=behavior_signals, scope="session-42"
            )
        ],
        loop=LoopConfig(policy=LoopPolicy(max_iterations=3)),
    )
)
```

[`behavior_middleware`](../api/integrations.md#agloom.behavior_middleware)
builds the same middleware with `behavior_signals` already attached:
`behavior_middleware(engine, scope="session-42")`.

BehaviorWeave keeps behavioral state per **scope**. By default the scope is
the LangGraph `thread_id` of the run, which is what you want with a
checkpointer. For runs without a thread, pass `scope=`: a fixed string, or a
callable that derives the scope from the tool-call request.

??? example "examples/16_behavior.py"

    ```python
    --8<-- "examples/16_behavior.py"
    ```

## ContextSage

[ContextSage](https://pypi.org/project/contextsage/) provides
`IntelligentSummarizationMiddleware`, an information-aware replacement for
LangChain's summarization middleware: it decides what must be preserved,
compacts structured content losslessly, summarizes the rest, and verifies that
every must-preserve fact survived. ContextSage 2.x is a core dependency of
Agloom, installed as `contextsage[langchain]`.

[`context_middleware`](../api/integrations.md#agloom.context_middleware)
builds it from a summary model and token budgets:

```python
from agloom import AgentConfig, context_middleware, create_agent

summarizer = context_middleware(
    model,  # the model that writes summaries
    context_tokens=128_000,
    summary_tokens=64_000,
    trigger=("tokens", 60_000),
    keep=("messages", 20),
)
agent = create_agent(AgentConfig(model=model, tools=tools, middleware=[summarizer]))
```

For full control, configure the middleware directly with one
`ContextSageConfig`:

```python
from contextsage import BudgetConfig, ContextSageConfig, ModelBudget, ReductionConfig
from contextsage.integrations.langchain import (
    IntelligentSummarizationMiddleware,
    LangChainMiddlewareConfig,
    LangChainSummaryModel,
    LangChainTokenCounter,
)

counter = LangChainTokenCounter()
summarizer = IntelligentSummarizationMiddleware(
    LangChainMiddlewareConfig(
        context=ContextSageConfig(
            model=LangChainSummaryModel(model),
            budget=BudgetConfig(
                target=ModelBudget(128_000),
                summary=ModelBudget(64_000),
                target_counter=counter,
                summary_counter=counter,
            ),
            reduction=ReductionConfig(
                trigger=("tokens", 60_000), keep=("messages", 20)
            ),
        )
    )
)
```

??? example "examples/14_context.py"

    ```python
    --8<-- "examples/14_context.py"
    ```

## Other LangChain middleware

Every LangChain middleware works, for example:

```python
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    PIIMiddleware,
    ToolRetryMiddleware,
)

agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        middleware=[
            PIIMiddleware("email", strategy="redact"),
            ToolRetryMiddleware(max_retries=2),
            ModelCallLimitMiddleware(run_limit=25),
        ],
    )
)
```

More ready-made middleware for skills, clarifying questions, admission
control, and tool-output parsing is described in
[Ecosystem packages](ecosystem.md).

## Composing middleware

- **Order is explicit.** Middleware runs in the order you list it, with
  LangChain's semantics: each entry wraps the ones after it. For example, list
  ContextSage before BehaviorWeave so summarization happens before every model
  call and behavioral checks run closest to the tools.
- **Instances are shared.** One middleware instance serves every agent of
  every topology. Stateful middleware, such as BehaviorWeave, therefore sees
  the whole run within its scope, across workers.
- **Names must be unique.** LangChain requires distinct middleware names
  within one agent; when you use two instances of the same class, give them
  distinct names, for example with `name=` where the class accepts it.
- **Human-in-the-loop.** LangChain's `HumanInTheLoopMiddleware` adds
  tool-call review in every topology; see
  [Human-in-the-loop](../guides/human-in-the-loop.md). For consequential
  tools, prefer [policy approvals](../concepts/policies.md): they are
  durable, audited, and execute exactly once.
