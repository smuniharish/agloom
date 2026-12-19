# Human-in-the-loop and resume

This guide shows how to make runs durable, pause them for people (policy
approvals, tool-call reviews, breakpoints, and loop pauses), and resume them
exactly where they stopped, including after a crash. For how checkpoints and
conversation memory work, see [Memory and checkpoints](../concepts/memory.md).

**Goal:** a run that waits for a human decision without holding a process,
and continues without repeating completed work.

## Prerequisites

- A LangGraph checkpointer: `InMemorySaver` for development, `SqliteSaver`
  (`agloom[sqlite]`) for one node, `PostgresSaver` or `AsyncPostgresSaver`
  (`agloom[postgres]`) in production.
- An authorizer function that decides whether the current caller may use a
  `thread_id`.

## Enable checkpointing

```python
from langgraph.checkpoint.memory import InMemorySaver

from agloom import AgentConfig, CheckpointConfig, create_agent


def authorize(thread_id: str) -> bool:
    return thread_id.startswith("case-")  # check ownership in a real application


agent = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        checkpoint=CheckpointConfig(checkpointer=InMemorySaver(), authorizer=authorize),
    )
)
config = {"configurable": {"thread_id": "case-17"}}
```

`CheckpointConfig` requires an `authorizer` with a checkpointer. Every
invocation, stream, resume, and state read then needs
`configurable.thread_id`, and a thread the authorizer rejects raises
[`ConfigurationError`](../api/errors.md#agloom.ConfigurationError) before
anything runs.

Each thread keeps its conversation, so send only the new user message on each
turn:

```python
agent.invoke("My order number is A-1002.", config)
answer = agent.invoke("When will it arrive?", config)
print(answer.content)
```

## Know the kinds of pauses

| Pause | Caused by | Interrupt value | Resume with |
| --- | --- | --- | --- |
| Approval | A consequential tool call waiting for a reviewer | `type` [`APPROVAL_INTERRUPT`](../api/policy.md#agloom.APPROVAL_INTERRUPT) and `action_id` | `agent.resume(ResumeRequest(config=config))` after the reviewer decided in agentbarrier |
| Reconciliation | A consequential tool that raised, so its outcome is unknown | `type` [`RECONCILIATION_INTERRUPT`](../api/policy.md#agloom.RECONCILIATION_INTERRUPT) | `agent.resume(ResumeRequest(config=config))` after an operator reconciled the action |
| Tool-call review | LangChain's `HumanInTheLoopMiddleware` in `middleware=` | `action_requests` and `review_configs` | `agent.resume(ResumeRequest(config=config, value={"decisions": [...]}))` |
| Breakpoint | `CheckpointConfig(interrupt_before=...)` or `interrupt_after=` | `type` [`BREAKPOINT_INTERRUPT`](../api/agent.md#agloom.BREAKPOINT_INTERRUPT) | `agent.resume(ResumeRequest(config=config))` |
| Loop pause | Loop Engineering waiting for a human | `type` [`LOOP_INTERRUPT`](../api/loop.md#agloom.LOOP_INTERRUPT) | `agent.resume(ResumeRequest(config=config, value="feedback text"))` |

`invoke` raises [`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused)
with the pending `interrupts` and the `thread_id`. `invoke_loop` returns the
same information as data: `result.paused` and `result.interrupts`. Route each
pause to the right people by its type:

```python
from agloom import APPROVAL_INTERRUPT, RECONCILIATION_INTERRUPT, ExecutionPaused


def route(paused: ExecutionPaused) -> str:
    value = paused.interrupts[0].value
    kind = value.get("type") if isinstance(value, dict) else None
    if kind == APPROVAL_INTERRUPT:
        return "reviewers"
    if kind == RECONCILIATION_INTERRUPT:
        return "operators"
    return "developers"  # tool-call reviews, breakpoints, and loop pauses
```

## Handle each pause

### Policy approvals

A consequential tool call that matches an approval rule pauses the run. A
reviewer approves or rejects the action in agentbarrier, and
`agent.resume(ResumeRequest(config=config))` runs an approved call at most once or fails closed
on a rejection. See [Write policies](writing-policies.md#decide-approvals).

### Reconciliations

When a consequential tool raises in a checkpointed run, its outcome is
unknown, and the run pauses until an operator checks the external system and
reconciles the action in agentbarrier. `agent.resume(ResumeRequest(config=config))` then retries the
call: a committed result is replayed, a not-committed action runs exactly
once, and an unreconciled action pauses again. See
[Failures and reconciliation](../concepts/policies.md#failures-and-reconciliation).

### Tool-call review

LangChain's `HumanInTheLoopMiddleware` pauses before selected tools run, so a
person can approve, edit, or reject each call. It applies to every
tool-capable agent in every topology:

```python
from agloom import ResumeRequest

from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain_core.tools import tool

from agloom import ExecutionPaused


@tool
def restock(sku: str, units: int) -> str:
    """Order more units of a SKU from the supplier."""
    return f"ordered {units} units of {sku}"


supervised = create_agent(
    AgentConfig(
        model=model,
        tools=[restock],
        middleware=[HumanInTheLoopMiddleware(interrupt_on={"restock": True})],
        checkpoint=CheckpointConfig(checkpointer=InMemorySaver(), authorizer=authorize),
    )
)
config = {"configurable": {"thread_id": "case-19"}}
try:
    supervised.invoke("Restock 40 units of SKU-778.", config)
except ExecutionPaused as paused:
    for action in paused.interrupts[0].value["action_requests"]:
        print(action["name"], action["args"])
    answer = supervised.resume(ResumeRequest(config=config, value={"decisions": [{"type": "approve"}]}))
    print(answer.content)
```

Resume with one decision per action request, in order: `{"type": "approve"}`,
`{"type": "edit", "edited_action": {"name": ..., "args": {...}}}`,
`{"type": "reject", "message": "..."}`, or
`{"type": "respond", "message": "..."}`. Limit the choices per tool with
`interrupt_on={"restock": {"allowed_decisions": ["approve", "reject"]}}`.

Tool-call review is a conversational control. For actions that must be
authorized against rules, bound to their exact arguments, and executed exactly
once with an audit trail, use policy approvals.

### Breakpoints

Breakpoints are debugging stops before or after a node of a topology. Node
names are topology specific, so breakpoints require exactly one explicit
`TopologyConfig(pattern=...)`; `AgentConfig` raises Pydantic's
`ValidationError` otherwise. Recursive child runs never stop at breakpoints.

```python
from agloom import ResumeRequest

from agloom import BREAKPOINT_INTERRUPT, ExecutionPaused, TopologyConfig

debugged = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status],
        topology=TopologyConfig(pattern="react"),
        checkpoint=CheckpointConfig(
            checkpointer=InMemorySaver(),
            authorizer=authorize,
            interrupt_before=["tools"],
        ),
    )
)
config = {"configurable": {"thread_id": "case-18"}}
try:
    debugged.invoke("Where is order A-1001?", config)
except ExecutionPaused as paused:
    assert paused.interrupts[0].value["type"] == BREAKPOINT_INTERRUPT
    answer = debugged.resume(ResumeRequest(config=config))  # run the tool call and finish
```

The interrupt value lists the configured breakpoints:
`{"type": BREAKPOINT_INTERRUPT, "interrupt_before": [...], "interrupt_after": [...]}`.

#### Breakpoint node names

`interrupt_before` and `interrupt_after` accept these node names of the pinned
topology:

| Topology | Node names |
| --- | --- |
| ReAct | `model`, `tools` |
| Supervisor | `supervisor`, `worker_<i>_<name>`, `synthesize` |
| Swarm | `peer_<i>_<name>`, `finish` |
| Blackboard | `contributor_<i>_<name>`, `synthesize` |
| Pipeline | `stage_<i>_<name>`; without configured stages, `stage_0_analyze`, `stage_1_draft`, `stage_2_finalize` |
| Planner | `plan`, `step`, `join`, `synthesize` |
| Reflection | `draft`, `review`, `revise` |
| Hybrid | `child_<i>_<topology>`, for example `child_0_react` |

Naming rules for the generated names:

- `<i>` is the zero-based position of the worker in `TopologyConfig(workers=...)`,
  of the stage in `stages=`, or of the child in `composition=`.
- `<name>` is the worker or stage name, lowercased, with every run of
  characters other than letters, digits, and `_` replaced by `_` and leading
  or trailing `_` removed. For example, the worker `"Billing Agent"` at
  position 0 of a Supervisor is `worker_0_billing_agent`.
- `<topology>` is the child topology's name, such as `react` or `reflection`.

A name that is not a node of the pinned topology makes `create_agent` raise
[`CompilationError`](../api/errors.md#agloom.CompilationError). The message
lists the unknown names and the valid nodes of that topology, for example
`unknown breakpoint node(s) plan for the react topology; valid nodes: model, tools`.

### Loop pauses

With `LoopPolicy(allow_human_intervention=True)`, the loop can pause for a
person, for example when progress stagnates. The resume value becomes
standing feedback for this and every later iteration:

```python
from agloom import ResumeRequest

answer = agent.resume(ResumeRequest(config=config, value="Focus on orders shipped after 1 October."))
```

You can also pass `{"feedback": ["first note", "second note"]}`. See
[Run objective loops](loops.md#bring-humans-in).

??? example "examples/20_hitl.py: tool-call review and breakpoints"

    ```python
    --8<-- "examples/20_hitl.py"
    ```

## Resume

`agent.resume(ResumeRequest(config=config, value=True))` and `await agent.aresume(ResumeRequest(config=config, value=value))`
continue a thread:

- every pending interrupt of the thread receives `value`;
- a thread stopped at a breakpoint, or interrupted by a crash or a
  cancellation, continues from its last checkpoint;
- completed steps, including completed loop iterations and executed
  consequential tools, are not repeated;
- the run keeps the execution it paused in (the same topology and
  capabilities) instead of analyzing the task again;
- a thread with nothing to resume raises
  [`ConfigurationError`](../api/errors.md#agloom.ConfigurationError).

`agent.invoke(None, config)` and `agent.invoke_loop(LoopInvocationRequest(input=None, config=config))` (and their
async variants) also continue a checkpointed thread. Inspect a thread with
`agent.get_state(config)` or `await agent.aget_state(config)`, which return the
LangGraph `StateSnapshot` including pending interrupts.

## Recover after a crash

When a process dies mid-run, the checkpoint keeps every completed step. Call
`agent.resume(ResumeRequest(config=config))` with the same `thread_id` from any process that shares
the checkpointer. Consequential tools are protected twice, by the checkpoint
and by agentbarrier's idempotent claim, so a call that was running when the
process died is never repeated silently: its outcome becomes unknown and
needs reconciliation. In production, run agents from a durable job queue and
re-enqueue interrupted runs; see
[Deploy to production](production.md#background-execution).

??? example "examples/21_checkpoint_resume.py"

    ```python
    --8<-- "examples/21_checkpoint_resume.py"
    ```

## Agents inside another graph

An agent can run as a node of your own LangGraph graph. Pass the node's
`config` to the agent and give the agent the enclosing graph's checkpointer:
the agent then runs in the enclosing thread, a pause reaches your graph as a
LangGraph interrupt, and resuming your graph resumes the agent.

```python
from typing import TypedDict

from agentbarrier import Decision
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

saver = InMemorySaver()
agent = create_agent(
    AgentConfig(
        model=model,
        tools=[lookup_order, refund_order],
        policy=policy,  # a PolicyManager; see "Write policies"
        checkpoint=CheckpointConfig(checkpointer=saver, authorizer=authorize),
    )
)


class Ticket(TypedDict, total=False):
    request: str
    answer: str


def support(state: Ticket, config: RunnableConfig) -> dict[str, str]:
    return {"answer": agent.invoke(state["request"], config).text}


graph = (
    StateGraph(Ticket)
    .add_node("support", support)
    .add_edge(START, "support")
    .add_edge("support", END)
    .compile(checkpointer=saver)
)
config = {"configurable": {"thread_id": "case-20"}}
paused = graph.invoke({"request": "Refund order A-1042. Use request id R-88."}, config)
approval = paused["__interrupt__"][0].value
policy.store.decide(approval["action_id"], Decision.APPROVE, decided_by="alice")
answer = graph.invoke(Command(resume=True), config)["answer"]
```

An agent invoked with its own `thread_id` instead runs as a separate thread:
its pauses raise `ExecutionPaused` inside your node, and you resume it with
`agent.resume`.

!!! note "Resuming nested graphs"

    LangGraph re-runs the work that already finished in the interrupted step
    of a nested graph when it resumes
    ([langchain-ai/langgraph#9106](https://github.com/langchain-ai/langgraph/issues/9106)).
    Agloom's execution choice, finished topology results, and consequential
    actions are not affected, but in an agent paused inside another graph, loop
    evaluations and refreshes of earlier iterations run again. Run a
    multi-iteration loop that can pause as the top-level graph.

## Expected result

A paused run raises `ExecutionPaused` (or returns `result.paused` from
`invoke_loop`), holds no process while it waits, and `resume` completes it
without repeating completed steps or side effects.

## Related

- [Memory and checkpoints](../concepts/memory.md): threads, conversation memory, and checkpoint storage.
- [Policies and approvals](../concepts/policies.md): approvals and reconciliation.
- [Write policies](writing-policies.md) and [Deploy to production](production.md).
