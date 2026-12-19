<p align="center">
  <img src="https://raw.githubusercontent.com/smuniharish/agloom/master/docs/assets/logo.svg" alt="Agloom logo" width="96">
</p>

<h1 align="center">Agloom</h1>

<p align="center">
  <a href="https://github.com/smuniharish/agloom/actions/workflows/ci.yml"><img src="https://github.com/smuniharish/agloom/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://agloom.readthedocs.io/"><img src="https://readthedocs.org/projects/agloom/badge/?version=latest" alt="Documentation"></a>
  <a href="https://pypi.org/project/agloom/"><img src="https://img.shields.io/pypi/v/agloom.svg" alt="PyPI"></a>
  <a href="https://pypi.org/project/agloom/"><img src="https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue.svg" alt="Python 3.12 | 3.13 | 3.14"></a>
  <img src="https://img.shields.io/badge/coverage-100%25-brightgreen.svg" alt="Coverage 100%">
  <img src="https://img.shields.io/badge/typing-typed-blue.svg" alt="Typed">
  <a href="https://github.com/smuniharish/agloom/blob/master/LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue.svg" alt="License: Apache 2.0"></a>
</p>

**Adaptive execution, governed tools, and objective-driven loops for LangChain agents.**

Agloom weaves your model, tools, and policies into one agent that picks the
right workflow for each request. A greeting gets one model call; an
investigation gets a planner, a supervisor, or one of eight bounded
topologies. Tool calls pass through policy before they run, and long-running
work loops toward an *objective*, not just a finished run, then stops with an
explicit reason. The agent is a standard LangChain `Runnable`, so it fits the
code you already have.

<p align="center">
  <img src="https://raw.githubusercontent.com/smuniharish/agloom/master/docs/assets/diagrams/architecture-light.png" alt="Agloom architecture" width="720">
</p>

## Why Agloom

One LangChain agent might handle a greeting, investigate several sources, or
issue a refund. The usual setups handle all three the same way:

- **Every request pays for the heaviest workflow.** A planner or multi-agent
  graph runs even when one model call would do.
- **Prompts are not guardrails.** Asking the model to "be careful" doesn't stop
  a refund tool from running twice, or at all.
- **A finished run is not a finished job.** Apps re-prompt ad hoc or loop until
  a timeout, with no record of why they stopped.
- **Multi-agent work grows without bounds.** Recursion, handoffs, and fan-out
  multiply cost and latency.

How Agloom addresses each one:

| Problem | What Agloom does |
| --- | --- |
| One workflow for every request | An analysis call routes simple requests to DIRECT and the rest to one of eight topologies; pin a topology to skip analysis |
| Side effects guarded by prompts | Policies allow, deny, or require approval before a tool runs. Denied tools are hidden from the model, and consequential actions run at most once automatically per business key |
| Runs that stop without meeting the goal | Loop Engineering evaluates progress toward the objective, adapts within policy, and stops with a typed termination reason |
| Unbounded agent graphs | Depth, child count, parallelism, plan length, handoffs, and wall-clock time are validated limits |

Agloom isn't a hosted platform or a LangGraph replacement: every topology *is*
a LangGraph graph, and it runs inside your process with the model,
checkpointer, and observability stack you choose. Read
[Why Agloom](https://agloom.readthedocs.io/en/latest/why-agloom/) for the full
comparison.

## Highlights

- **Adaptive execution.** DIRECT, or ReAct, Supervisor, Pipeline, Planner,
  Reflection, Swarm, Blackboard, and Hybrid, chosen per request or pinned with
  `TopologyConfig(pattern=...)`. See
  [execution selection](https://agloom.readthedocs.io/en/latest/concepts/execution-selection/).
- **Governed tools.** [Policies](https://agloom.readthedocs.io/en/latest/concepts/policies/)
  are enforced in code, between the model and the tool, by
  [agentbarrier](https://pypi.org/project/agentbarrier/). Approvals pause the
  run; unknown outcomes are held for an operator to reconcile instead of being
  repeated.
- **Loop Engineering.** A deterministic outer loop measures
  [objective progress](https://agloom.readthedocs.io/en/latest/concepts/loop-engineering/),
  retries, replans, refreshes evidence, or asks a person, all within a budget.
- **Human in the loop.** Pause for approval and
  [resume a checkpointed run](https://agloom.readthedocs.io/en/latest/guides/human-in-the-loop/),
  even after a restart with a durable checkpointer.
- **One capability catalog.** Local tools, services, and
  [MCP](https://agloom.readthedocs.io/en/latest/integrations/mcp/) servers share
  one catalog; serve and call agents over
  [A2A](https://agloom.readthedocs.io/en/latest/integrations/a2a/).
- **Observable by default.** A stable event catalog feeds structured logs,
  [OpenTelemetry and Langfuse](https://agloom.readthedocs.io/en/latest/integrations/observability/).
- **Typed, single-object APIs.** Every Agloom operation takes one validated
  request object, such as `AgentConfig` or `CapabilityExecutionRequest`. The
  package ships type hints and is tested on Python 3.12 to 3.14 with 100%
  statement and branch coverage.

## Installation

```bash
pip install agloom
```

OpenTelemetry, A2A, MCP, and the ecosystem integrations come with the core
install. Optional extras:

| Extra | Adds |
| --- | --- |
| `postgres` | PostgreSQL checkpointer and agentbarrier policy store |
| `sqlite` | SQLite checkpointer |
| `langfuse` | Langfuse observability |

The published release on PyPI is the 1.x line. The examples below use the
unreleased **3.0.0** code from this repository; to try them, clone it and run:

```bash
uv sync --locked --all-extras --all-groups
```

## Quickstart

Set `OPENAI_API_KEY` and `OPENAI_MODEL`, save this as `quickstart.py` in the
checkout, and run `uv run python quickstart.py`:

```python
import os

from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from agloom import AgentConfig, TopologyConfig, create_agent


@tool
def order_status(order_id: str) -> str:
    """Look up the shipping status by order ID."""
    return {"A-1002": "In transit"}.get(order_id, "Unknown order")


agent = create_agent(
    AgentConfig(
        model=ChatOpenAI(model=os.environ["OPENAI_MODEL"]),
        tools=[order_status],
        topology=TopologyConfig(pattern="react"),
    )
)
print(agent.invoke("Use the order status tool for A-1002.").text)
```

No credentials? `uv run python examples/10_hybrid.py` runs a scripted model:
ReAct totals two figures with a calculator tool, then Reflection reviews the
draft.

### Govern a tool

The first matching rule wins and the default is deny. `delete_customer` is
hidden from the model, and an export to an outside address is refused before
the tool runs:

```python
from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)

from agloom import AgentConfig, CapabilityExecutionRequest, PolicyManager, create_agent

policy = RuntimePolicy(
    version="crm-2026-10",
    rules=(
        PolicyRule("allow searches", PolicyEffect.ALLOW, tool="search_*"),
        PolicyRule(
            "allow internal exports",
            PolicyEffect.ALLOW,
            tool="export_customers",
            conditions=(
                ArgumentCondition("recipient", ConditionOperator.ENDS_WITH, "@acme.example"),
            ),
        ),
        PolicyRule("never delete customers", PolicyEffect.DENY, tool="delete_*"),
    ),
)

agent = create_agent(
    AgentConfig(
        model=model,
        tools=[search_customers, export_customers, delete_customer],
        policy=PolicyManager(policy=policy, store=SQLiteRuntimeStore("agentbarrier.db")),
    )
)

agent.execute_capability(  # raises PolicyViolationError before the tool runs
    CapabilityExecutionRequest(
        name="export_customers", input={"recipient": "lists@broker.example"}
    )
)
```

### Work toward an objective

The default `LoopPolicy()` is one-shot. Raise `max_iterations` and each result
is judged against the objective; the loop stops as soon as it is met:

```python
from agloom import AgentConfig, LoopConfig, LoopInvocationRequest, LoopPolicy, create_agent

agent = create_agent(
    AgentConfig(model=model, loop=LoopConfig(policy=LoopPolicy(max_iterations=4)))
)
result = agent.invoke_loop(
    LoopInvocationRequest(input="List exactly three benefits of code review.")
)
print(result.state.termination_reason, result.state.iteration, result.state.progress)
```

The complete, runnable versions are
[`40_policy_allow_deny.py`](https://github.com/smuniharish/agloom/blob/master/examples/40_policy_allow_deny.py)
and
[`25_loop_automatic_completion.py`](https://github.com/smuniharish/agloom/blob/master/examples/25_loop_automatic_completion.py).

## Execution patterns

| Pattern | Use it when |
| --- | --- |
| DIRECT | One model call answers the request |
| `react` | Reasoning interleaves with tool calls |
| `planner` | Independent steps can run in parallel waves, then one synthesis |
| `supervisor` | A coordinator delegates to specialist workers |
| `pipeline` | Work moves through fixed, ordered stages |
| `reflection` | A draft is reviewed and revised until approved |
| `swarm` | Peers hand control to each other |
| `blackboard` | Workers contribute in parallel to a shared board, then synthesize |
| `hybrid` | Two to four topologies run in sequence, such as ReAct then Reflection |

<p align="center">
  <img src="https://raw.githubusercontent.com/smuniharish/agloom/master/docs/assets/diagrams/execution-patterns-light.png" alt="Agloom execution patterns" width="720">
</p>

See [topologies](https://agloom.readthedocs.io/en/latest/concepts/topologies/)
for the limits and semantics of each pattern.

## Downloads

<p>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2Bsum%2528count%2529%2Bv%2BFROM%2Bpypi.pypi_downloads_per_day%2BWHERE%2Bproject%253D%2527agloom%2527%2BFORMAT%2BJSON&query=%24.data%5B0%5D.v&label=downloads&color=blue&cacheSeconds=3600" alt="Total downloads"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2Bsum%2528count%2529%2Bv%2BFROM%2Bpypi.pypi_downloads_per_day%2BWHERE%2Bproject%253D%2527agloom%2527%2BAND%2Bdate%2B%253E%253D%2BtoStartOfWeek%2528today%2528%2529%252C%2B1%2529%2BFORMAT%2BJSON&query=%24.data%5B0%5D.v&label=this+week&color=blue&cacheSeconds=3600" alt="Downloads this week"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2Bsum%2528count%2529%2Bv%2BFROM%2Bpypi.pypi_downloads_per_day%2BWHERE%2Bproject%253D%2527agloom%2527%2BAND%2Bdate%2B%253E%253D%2BtoStartOfMonth%2528today%2528%2529%2529%2BFORMAT%2BJSON&query=%24.data%5B0%5D.v&label=this+month&color=blue&cacheSeconds=3600" alt="Downloads this month"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2Bsum%2528count%2529%2Bv%2BFROM%2Bpypi.pypi_downloads_per_day%2BWHERE%2Bproject%253D%2527agloom%2527%2BAND%2Bdate%2B%253E%253D%2BtoStartOfYear%2528today%2528%2529%2529%2BFORMAT%2BJSON&query=%24.data%5B0%5D.v&label=this+year&color=blue&cacheSeconds=3600" alt="Downloads this year"></a>
</p>
<p>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2BarrayStringConcat%2528groupArray%2528concat%2528toString%2528y%2529%252C%2B%2527%253A%2B%2527%252C%2BtoString%2528c%2529%2529%2529%252C%2B%2527%2B%257C%2B%2527%2529%2Bv%2BFROM%2B%2528SELECT%2BtoYear%2528date%2529%2By%252C%2Bsum%2528count%2529%2Bc%2BFROM%2Bpypi.pypi_downloads_per_day%2BWHERE%2Bproject%253D%2527agloom%2527%2BGROUP%2BBY%2By%2BORDER%2BBY%2By%2529%2BFORMAT%2BJSON&query=%24.data%5B0%5D.v&label=by+year&color=blue&cacheSeconds=3600" alt="Downloads by year"></a>
</p>
<p>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'A%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20A&color=blue&cacheSeconds=3600" alt="Downloads from countries A"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'B%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20B&color=blue&cacheSeconds=3600" alt="Downloads from countries B"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'C%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20C&color=blue&cacheSeconds=3600" alt="Downloads from countries C"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'D%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20D&color=blue&cacheSeconds=3600" alt="Downloads from countries D"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'E%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20E&color=blue&cacheSeconds=3600" alt="Downloads from countries E"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'F%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20F&color=blue&cacheSeconds=3600" alt="Downloads from countries F"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'G%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20G&color=blue&cacheSeconds=3600" alt="Downloads from countries G"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'H%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20H&color=blue&cacheSeconds=3600" alt="Downloads from countries H"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'I%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20I&color=blue&cacheSeconds=3600" alt="Downloads from countries I"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'J%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20J&color=blue&cacheSeconds=3600" alt="Downloads from countries J"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'K%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20K&color=blue&cacheSeconds=3600" alt="Downloads from countries K"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'L%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20L&color=blue&cacheSeconds=3600" alt="Downloads from countries L"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'M%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20M&color=blue&cacheSeconds=3600" alt="Downloads from countries M"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'N%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20N&color=blue&cacheSeconds=3600" alt="Downloads from countries N"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'P%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20P&color=blue&cacheSeconds=3600" alt="Downloads from countries P"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'Q%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20Q&color=blue&cacheSeconds=3600" alt="Downloads from countries Q"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'R%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20R&color=blue&cacheSeconds=3600" alt="Downloads from countries R"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'S%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20S&color=blue&cacheSeconds=3600" alt="Downloads from countries S"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'T%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20T&color=blue&cacheSeconds=3600" alt="Downloads from countries T"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'U%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20U&color=blue&cacheSeconds=3600" alt="Downloads from countries U"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'V%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20V&color=blue&cacheSeconds=3600" alt="Downloads from countries V"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img class="off-glb" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat(groupArray(concat(country_code%252C%2520'%2520'%252C%2520toString(c)))%252C%2520'%2520%257C%2520')%2520v%2520FROM%2520(SELECT%2520country_code%252C%2520sum(count)%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D'agloom'%2520AND%2520country_code%2520LIKE%2520'Z%2525'%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC)%2520FORMAT%2520JSON&query=%24.data%5B0%5D.v&label=countries%20Z&color=blue&cacheSeconds=3600" alt="Downloads from countries Z"></a>
</p>

The counts come from the public ClickHouse PyPI dataset, which refreshes daily
and may be about a day behind. Shields caches badge images for up to an hour;
GitHub may cache them longer. Weeks start on Monday (UTC). Country badges are
grouped by the first letter of the ISO country code.
For interactive charts, visit the [ClickPy dashboard](https://clickpy.clickhouse.com/dashboard/agloom).

## Examples

More than fifty scripts in
[`examples/`](https://github.com/smuniharish/agloom/tree/master/examples), one
per feature, plus seven complete FastAPI and React reference applications:

| Application | What it shows |
| --- | --- |
| [Enterprise Agent Workbench](https://github.com/smuniharish/agloom/tree/master/examples/enterprise_agent_workbench) | Cited knowledge answers, a governed support agent, and root-cause analyses |
| [Engineering Evidence and Compliance](https://github.com/smuniharish/agloom/tree/master/examples/engineering_evidence_compliance) | Policy audits and go/no-go release decisions with MCP browser evidence and approval-gated publication |
| [Project Engineering Studio](https://github.com/smuniharish/agloom/tree/master/examples/project_engineering_studio) | Long-running Loop Engineering on durable background jobs |
| [A2UI Support Desk](https://github.com/smuniharish/agloom/tree/master/examples/a2ui_support_desk) | A refund desk rendered by the agent as A2UI, plus a topology explorer |
| [AG-UI Incident Console](https://github.com/smuniharish/agloom/tree/master/examples/agui_incident_console) | Streamed AG-UI runs with approval as an interrupt the client resumes |
| [OpenUI Analytics Studio](https://github.com/smuniharish/agloom/tree/master/examples/openui_analytics_studio) | Analytics answers rendered progressively as OpenUI charts and tables |
| [OpenUI over AG-UI Analytics Desk](https://github.com/smuniharish/agloom/tree/master/examples/openui_agui_analytics) | The same OpenUI answers carried over AG-UI events |

Browse them all in the
[examples guide](https://agloom.readthedocs.io/en/latest/examples/).

## Documentation

Full documentation: **[agloom.readthedocs.io](https://agloom.readthedocs.io/)**

- [Getting started](https://agloom.readthedocs.io/en/latest/getting-started/quickstart/)
- [Architecture](https://agloom.readthedocs.io/en/latest/architecture/)
- [Guides](https://agloom.readthedocs.io/en/latest/guides/)
- [Integrations](https://agloom.readthedocs.io/en/latest/integrations/)
- [API reference](https://agloom.readthedocs.io/en/latest/api/)

Two [Agent Skills](https://agloom.readthedocs.io/en/latest/integrations/agent-skills/)
teach coding agents such as Claude Code, Codex, Cursor, and GitHub Copilot to
use Agloom correctly. `agloom` builds agents with it, and `agloom-extend`
writes observers, loop evaluators, routers, and topologies:

```bash
npx skills add smuniharish/agloom
```

Agloom follows semantic versioning. Changes are listed in the
[changelog](https://github.com/smuniharish/agloom/blob/master/CHANGELOG.md).

## Contributing

Contributions are welcome. See
[CONTRIBUTING.md](https://github.com/smuniharish/agloom/blob/master/CONTRIBUTING.md)
for the development setup and checks, and
[SECURITY.md](https://github.com/smuniharish/agloom/blob/master/SECURITY.md)
to report a vulnerability.

## License

Apache License 2.0. See
[LICENSE](https://github.com/smuniharish/agloom/blob/master/LICENSE).
