# Topologies

Agloom runs each request either DIRECT or in one of eight topologies. DIRECT
is an execution mode, not a topology. This page describes what each topology
does, when to use it, and which `TopologyConfig` and `ExecutionLimits` settings
shape it. To let Agloom choose per request, see
[Execution selection](execution-selection.md).

Inside every topology, each worker, stage, plan step, and peer is a
tool-capable LangChain agent that uses the tools routed for the request, your
[middleware](../integrations/middleware.md), and your
[policy](policies.md).

| Mode | What it does | Configuration | Bounded by |
|---|---|---|---|
| [DIRECT](#direct) | One model call, no tools | `system_prompt` | none |
| [ReAct](#react) | Reasoning interleaved with tool calls | `system_prompt` | loop tool-call budget |
| [Supervisor](#supervisor) | A coordinator delegates to specialist workers | `workers` | `max_handoffs` |
| [Pipeline](#pipeline) | Fixed, ordered stages | `stages` | number of stages |
| [Planner](#planner) | A dependency-aware plan, run in parallel waves | `limits` | `max_plan_steps`, `max_workers`, recursion |
| [Reflection](#reflection) | Draft, review, and revise until approved | `max_reflections` | 1 to 5 rounds |
| [Swarm](#swarm) | Peers hand control to each other | `workers` | `max_handoffs` |
| [Blackboard](#blackboard) | Parallel contributions to a shared board, then synthesis | `workers` | `max_workers` |
| [Hybrid](#hybrid) | Two to four topologies in sequence | `composition` | per child |

Supervisor, Swarm, Planner, and Reflection make structured routing decisions,
so they need a chat model that supports structured output.

## DIRECT

One model call with your `system_prompt` and the conversation. DIRECT offers
the model no tools. When you configure middleware, the call runs through it,
so guardrails, redaction, and summarization apply to direct answers too.
Automatic selection chooses DIRECT when the request needs no tools or
orchestration; you cannot pin DIRECT with `pattern`.

??? example "examples/01_direct.py"

    ```python
    --8<-- "examples/01_direct.py"
    ```

## ReAct

![ReAct topology](../assets/diagrams/topology-react-light.png#only-light)
![ReAct topology](../assets/diagrams/topology-react-dark.png#only-dark)

The standard LangChain agent loop: the model reasons, calls tools, observes
the results, and repeats until it answers. Use it for requests that need tools
but no further structure.

```python
from agloom import AgentConfig, TopologyConfig, create_agent

agent = create_agent(
    AgentConfig(
        model=model, tools=[order_status], topology=TopologyConfig(pattern="react")
    )
)
```

??? example "examples/04_react_tools.py"

    ```python
    --8<-- "examples/04_react_tools.py"
    ```

## Supervisor

![Supervisor topology](../assets/diagrams/topology-supervisor-light.png#only-light)
![Supervisor topology](../assets/diagrams/topology-supervisor-dark.png#only-dark)

A coordinator delegates to specialist workers in a bounded loop. On each turn
it chooses the next worker and writes a precise assignment, or finishes with
the complete answer. Each worker sees the request, its assignment, and the
results of earlier workers. Delegation stops when the supervisor finishes or
after `ExecutionLimits.max_handoffs` delegations; the final answer is then
synthesized from the workers' results if the supervisor did not write one.

```python
from agloom import AgentConfig, TopologyConfig, WorkerSpec, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        tools=[search_logs, query_metrics],
        topology=TopologyConfig(
            pattern="supervisor",
            workers=[
                WorkerSpec(name="logs", description="Investigates application logs."),
                WorkerSpec(name="metrics", description="Analyzes service metrics."),
            ],
        ),
    )
)
```

Use it when distinct specialists should be coordinated centrally and the order
of work depends on intermediate results.

??? example "examples/05_supervisor.py"

    ```python
    --8<-- "examples/05_supervisor.py"
    ```

## Pipeline

![Pipeline topology](../assets/diagrams/topology-pipeline-light.png#only-light)
![Pipeline topology](../assets/diagrams/topology-pipeline-dark.png#only-dark)

Ordered, tool-capable stages; each stage receives the previous stage's output.
A [`PipelineStage`](../api/models.md#agloom.PipelineStage) has a unique `name`,
an `instruction`, and an optional `transform` function applied to its text
output before the next stage runs. Without configured or proposed stages,
three default stages run: analyze, draft, and finalize.

```python
from agloom import AgentConfig, PipelineStage, TopologyConfig, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        topology=TopologyConfig(
            pattern="pipeline",
            stages=[
                PipelineStage(name="extract", instruction="Extract every requirement."),
                PipelineStage(
                    name="draft", instruction="Draft a response meeting them."
                ),
                PipelineStage(
                    name="polish",
                    instruction="Tighten the wording.",
                    transform=str.strip,
                ),
            ],
        ),
    )
)
```

Use it when work must always pass through the same ordered stages.

??? example "examples/06_pipeline.py"

    ```python
    --8<-- "examples/06_pipeline.py"
    ```

## Planner

![Planner topology](../assets/diagrams/topology-planner-light.png#only-light)
![Planner topology](../assets/diagrams/topology-planner-dark.png#only-dark)

The model writes a plan of self-contained steps with ids and dependencies.
Agloom validates it: at most `max_plan_steps` steps, unique ids, known
dependencies, and no cycles. An invalid plan gets one correction round with the
validation error; if it is still invalid, the run fails with
[`ExecutionError`](../api/errors.md#agloom.ExecutionError).

Agloom then runs the plan in waves: every step whose dependencies are complete
runs in parallel, at most `ExecutionLimits.max_workers` at a time, and the
remaining steps follow in later waves. A final synthesis combines all step
results into the answer.

```python
from agloom import AgentConfig, ExecutionLimits, TopologyConfig, create_agent

agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        topology=TopologyConfig(pattern="planner"),
        limits=ExecutionLimits(max_plan_steps=6, max_workers=3),
    )
)
```

Use it when a task decomposes into dependent steps, some of which can run in
parallel. With recursion enabled (`ExecutionLimits(max_depth=...)`), each step
runs as a recursive child execution that can choose its own topology; see
[Limits and recursion](limits.md#recursion).

??? example "examples/03_planner.py"

    ```python
    --8<-- "examples/03_planner.py"
    ```

## Reflection

![Reflection topology](../assets/diagrams/topology-reflection-light.png#only-light)
![Reflection topology](../assets/diagrams/topology-reflection-dark.png#only-dark)

The model drafts a complete answer, a structured review approves it or lists
concrete issues, and a revision resolves them. The run ends as soon as a
review approves the answer, or after `TopologyConfig(max_reflections=...)`
review-and-revise rounds (1 to 5, default 1).

```python
agent = create_agent(
    AgentConfig(
        model=model, topology=TopologyConfig(pattern="reflection", max_reflections=2)
    )
)
```

Reflection improves one answer within one execution. To judge whether a whole
execution met its objective, and to retry or change approach, use
[Loop Engineering](loop-engineering.md).

??? example "examples/07_reflection.py"

    ```python
    --8<-- "examples/07_reflection.py"
    ```

## Swarm

![Swarm topology](../assets/diagrams/topology-swarm-light.png#only-light)
![Swarm topology](../assets/diagrams/topology-swarm-dark.png#only-dark)

Peers work in turn and hand control to each other. The first configured worker
starts; each turn adds a contribution and names the next peer, or stops with
the complete answer. Each transfer of control to a named peer, including back
to the same peer, is one handoff; the first peer's turn is not. At most
`ExecutionLimits.max_handoffs` transfers happen, so at most `max_handoffs + 1`
turns run. If no peer wrote the final answer, it is written from the
contributions.

```python
agent = create_agent(
    AgentConfig(
        model=model,
        topology=TopologyConfig(
            pattern="swarm",
            workers=[
                WorkerSpec(name="triage", description="Classifies the request."),
                WorkerSpec(name="billing", description="Resolves billing questions."),
                WorkerSpec(name="technical", description="Resolves technical issues."),
            ],
        ),
    )
)
```

Use it when the right specialist emerges as the work unfolds rather than from
a central plan.

??? example "examples/08_swarm.py"

    ```python
    --8<-- "examples/08_swarm.py"
    ```

## Blackboard

![Blackboard topology](../assets/diagrams/topology-blackboard-light.png#only-light)
![Blackboard topology](../assets/diagrams/topology-blackboard-dark.png#only-dark)

Every worker contributes to a shared board in parallel, at most
`ExecutionLimits.max_workers` at a time; a synthesis then combines the
contributions and resolves conflicts explicitly. Use it for independent
perspectives on one question, such as security, cost, and reliability reviews
of a design.

```python
agent = create_agent(
    AgentConfig(
        model=model,
        topology=TopologyConfig(
            pattern="blackboard",
            workers=[
                WorkerSpec(name="security", description="Reviews security risks."),
                WorkerSpec(name="cost", description="Estimates cost impact."),
                WorkerSpec(
                    name="reliability", description="Assesses reliability risks."
                ),
            ],
        ),
    )
)
```

??? example "examples/09_blackboard.py"

    ```python
    --8<-- "examples/09_blackboard.py"
    ```

## Hybrid

![Hybrid topology](../assets/diagrams/topology-hybrid-light.png#only-light)
![Hybrid topology](../assets/diagrams/topology-hybrid-dark.png#only-dark)

Runs two to four distinct topologies in sequence; each receives the previous
one's result as context. A composition cannot contain Hybrid. The children
share the agent's workers, stages, and system prompt.

```python
agent = create_agent(
    AgentConfig(
        model=model,
        tools=tools,
        topology=TopologyConfig(pattern="hybrid", composition=["react", "reflection"]),
    )
)
```

`composition` is required when `pattern` names Hybrid and is rejected when
Hybrid cannot be selected. In automatic mode without a composition, the task
analysis proposes one.

??? example "examples/10_hybrid.py"

    ```python
    --8<-- "examples/10_hybrid.py"
    ```

## Workers

Supervisor, Swarm, and Blackboard use the workers in
`TopologyConfig(workers=...)`. A [`WorkerSpec`](../api/models.md#agloom.WorkerSpec)
has a unique `name` (up to 80 characters), a `description` of its scope, and
optional `instructions`. `FINISH` and `STOP` are reserved and cannot name a
worker.

- **Isolation.** A worker sees the request, its assignment, and the results
  that the topology passes on from other workers, never their internal
  messages or tool calls. Tools, policy, and budgets are shared with the run.
- **Timeouts.** `ExecutionLimits(worker_timeout=...)` bounds each worker run
  and raises [`WorkerTimeoutError`](../api/errors.md#agloom.WorkerTimeoutError)
  when exceeded. Asynchronous workers are cancelled at the deadline.
  Synchronous code cannot be interrupted, so a synchronous worker stops at its
  next model or tool boundary, and a result it returns after the deadline is
  discarded and reported as a timeout, never as completed.
- **Lifecycle events.** Each worker run emits `WorkerStarted` (or
  `WorkerResumed`) and ends with `WorkerCompleted`, `WorkerFailed`,
  `WorkerCancelled`, `WorkerTimedOut`, or `WorkerPaused`; see the
  [event catalog](observability.md#event-catalog).
- **Recovery.** With a checkpointer, completed workers are not run again when
  a paused or interrupted run resumes; see
  [Memory and checkpoints](memory.md).

## Choosing a topology

| If the work... | Prefer |
|---|---|
| needs no tools or structure | DIRECT |
| needs tools, step by step | ReAct |
| needs specialists, coordinated centrally | Supervisor |
| always follows the same ordered stages | Pipeline |
| decomposes into dependent steps, some parallel | Planner |
| must be reviewed before it is returned | Reflection |
| moves between specialists as it unfolds | Swarm |
| benefits from independent parallel perspectives | Blackboard |
| needs two to four structures in sequence | Hybrid |

## Replacing a built-in topology

To change how a topology is built, implement the
[`Topology`](../api/models.md#agloom.Topology) protocol and register it with
[`ArchitectureCompiler`](../api/models.md#agloom.ArchitectureCompiler):
`TopologyConfig(compiler=ArchitectureCompiler(topologies={TopologyName.REACT: MyReAct()}))`.
Topologies you do not replace keep the built-in implementation.

Breakpoints (`CheckpointConfig(interrupt_before=...)` and `interrupt_after=`)
require one explicitly pinned topology; see
[Human-in-the-loop](../guides/human-in-the-loop.md#breakpoints).
