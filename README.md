<p align="center">
  <img src="https://raw.githubusercontent.com/smuniharish/agloom/master/docs/assets/logo.svg" alt="Agloom logo" width="96">
</p>

<h1 align="center">Agloom</h1>

<p align="center">
  <strong>Intelligent execution for autonomous AI agents.</strong><br>
  Adaptive execution, orchestration, governed tool use, and objective-driven loops in one <code>create_agent</code> call.
</p>

<p align="center">
  <a href="https://github.com/smuniharish/agloom/actions/workflows/ci.yml"><img src="https://github.com/smuniharish/agloom/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://agloom.readthedocs.io/en/latest/"><img src="https://readthedocs.org/projects/agloom/badge/?version=latest" alt="Documentation"></a>
  <a href="https://pypi.org/project/agloom/"><img src="https://img.shields.io/pypi/v/agloom.svg" alt="PyPI"></a>
  <a href="https://pypi.org/project/agloom/"><img src="https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue.svg" alt="Python 3.12 | 3.13 | 3.14"></a>
  <img src="https://img.shields.io/badge/coverage-100%25-brightgreen.svg" alt="Coverage 100%">
  <img src="https://img.shields.io/badge/typing-typed-blue.svg" alt="Typed">
  <a href="https://github.com/smuniharish/agloom/blob/master/LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue.svg" alt="License: Apache 2.0"></a>
</p>

<p align="center">
  <a href="https://agloom.readthedocs.io/en/latest/">Documentation</a> &middot;
  <a href="https://agloom.readthedocs.io/en/latest/getting-started/quickstart/">Quickstart</a> &middot;
  <a href="https://agloom.readthedocs.io/en/latest/examples/">Examples</a> &middot;
  <a href="https://agloom.readthedocs.io/en/latest/api/">API reference</a> &middot;
  <a href="https://github.com/smuniharish/agloom/blob/master/CHANGELOG.md">Changelog</a>
</p>

---

Agloom provides adaptive execution, orchestration, tool governance, and
operational capabilities for complex autonomous agent systems.

Autonomous agents receive requests that range from a greeting to a multi-step
investigation, call tools that change real systems, and can finish a run
without errors yet without doing what was asked. Agloom analyzes each request
and runs it with the lightest execution structure that fits, checks every tool
call against an explicit policy, and can keep working until the objective is
met, within budgets you set. You configure all of it in one `AgentConfig`
passed to `create_agent`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/smuniharish/agloom/master/docs/assets/diagrams/architecture-dark.png">
  <img alt="Agloom architecture" src="https://raw.githubusercontent.com/smuniharish/agloom/master/docs/assets/diagrams/architecture-light.png" width="640">
</picture>

## Key capabilities

| Capability | What you get |
|---|---|
| **Adaptive execution** | Simple requests run DIRECT as one model call; others run in one of eight bounded execution topologies (ReAct, Supervisor, Pipeline, Planner, Reflection, Swarm, Blackboard, Hybrid), selected per request or pinned by you. |
| **Orchestration and coordination** | Supervisors, pipelines, planners, swarms, and shared blackboards coordinate specialist workers under explicit limits on depth, fan-out, handoffs, and time. |
| **Tool governance** | Allow, deny, or require human approval for every tool call, based on its validated arguments. Consequential tools get durable idempotency per business key: they run at most once automatically, repeats replay the recorded result, unknown outcomes wait for an operator, and every action leaves an audit receipt. |
| **Objective-driven loops** | Loop Engineering wraps a run in an outer loop that evaluates the objective, adapts within budgets, detects stagnation, and stops with a typed reason. One-shot by default. |
| **Reliability and long-running work** | Checkpointed pause and resume, human-in-the-loop, conversation memory, context management, cancellation, and structured output. |
| **Interoperability** | Local tools, application services, and MCP tools, resources, and prompts share one capability catalog; agents serve and call other agents over A2A with fail-closed authentication. |
| **Observability** | A stable event catalog feeds structured logs, OpenTelemetry traces and metrics, and Langfuse. |

## Why Agloom

- **The lightest execution that does the job.** Orchestration is applied only
  when a request needs it, so greetings do not pay for a multi-agent graph.
- **Side effects are governed in code, not in the prompt.** The policy sits
  between the model and every tool; denied tools are never offered.
- **Bounded by construction.** Depth, fan-out, handoffs, iterations, tool
  calls, and time all have validated limits.
- **Objectives, not just runs.** A run that finishes is not always a finished
  job; objective-driven loops measure progress and stop for explicit reasons.
- **Fits your existing stack.** Agloom uses established standards: agents are
  LangChain runnables, persistence is a LangGraph checkpointer, and remote
  capabilities connect over MCP and A2A.

Read more in [Why Agloom](https://agloom.readthedocs.io/en/latest/why-agloom/).

## Installation

```bash
pip install agloom
```

Agloom supports Python 3.12, 3.13, and 3.14. Optional extras add storage and
tracing backends:

```bash
pip install "agloom[sqlite]"     # SQLite checkpointer
pip install "agloom[postgres]"   # PostgreSQL checkpointer and policy store
pip install "agloom[langfuse]"   # Langfuse tracing
```

Agloom runs on LangChain and LangGraph, which are installed with it. Install
the LangChain integration for your model provider as well, for example
`pip install langchain-openai`.

## Quickstart

```python
import os

from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from agloom import AgentConfig, create_agent


@tool
def order_status(order_id: str) -> str:
    """Return the shipping status of an order, for example A-1001."""
    statuses = {
        "A-1001": "delivered on 2 October",
        "A-1002": "in transit, arriving 8 October",
    }
    return statuses.get(order_id.strip().upper(), "unknown order")


# Any LangChain chat model works. ChatOpenAI reads OPENAI_API_KEY, and
# OPENAI_BASE_URL for OpenAI-compatible endpoints.
model = ChatOpenAI(model=os.environ["OPENAI_MODEL"])
agent = create_agent(AgentConfig(model=model, tools=[order_status]))

print(agent.invoke("Write a one-line welcome for a new customer.").content)
print(agent.invoke("Where is order A-1002?").content)
```

The greeting runs DIRECT with a single model call; the order question runs the
ReAct topology and calls `order_status` once. To skip task analysis, pin a
topology with `topology=TopologyConfig(pattern="react")`.

## Example: approve large refunds

Policies are ordered rules; the first match wins and anything not allowed is
denied. Here a refund over 100 pauses the run until a reviewer approves it, and
then runs at most once:

```python
from agentbarrier import Decision
from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)
from langgraph.checkpoint.memory import InMemorySaver

from agloom import CheckpointConfig, ExecutionPaused, PolicyManager


@tool
def refund_order(order_id: str, amount: float, request_id: str) -> str:
    """Refund an order. request_id uniquely identifies the refund request."""
    return f"refunded {amount} EUR for order {order_id}"


policy = PolicyManager(
    policy=RuntimePolicy(
        version="support-v1",
        rules=(
            PolicyRule(
                "review large refunds",
                PolicyEffect.REQUIRE_APPROVAL,
                tool="refund_order",
                conditions=(ArgumentCondition("amount", ConditionOperator.GT, 100),),
            ),
            PolicyRule("allow refunds", PolicyEffect.ALLOW, tool="refund_order"),
            PolicyRule("allow status lookups", PolicyEffect.ALLOW, tool="order_status"),
        ),
    ),
    store=SQLiteRuntimeStore("agentbarrier.db"),
    consequential={"refund_order": "request_id"},  # business idempotency key
)
support = create_agent(
    AgentConfig(
        model=model,
        tools=[order_status, refund_order],
        policy=policy,
        checkpoint=CheckpointConfig(
            checkpointer=InMemorySaver(),
            authorizer=lambda thread_id: thread_id.startswith("ticket-"),
        ),
    )
)

config = {"configurable": {"thread_id": "ticket-4711"}}
try:
    support.invoke("Refund 240 EUR for order A-1001 with request id R-88.", config)
except ExecutionPaused as paused:
    action_id = paused.interrupts[0].value["action_id"]
    policy.store.decide(action_id, Decision.APPROVE, decided_by="alice")
    print(support.resume(config).content)  # the approved refund runs at most once
```

Learn more in [Policies and approvals](https://agloom.readthedocs.io/en/latest/concepts/policies/) and
[Loop Engineering](https://agloom.readthedocs.io/en/latest/concepts/loop-engineering/).

## Integrations

| Integration | How Agloom uses it |
|---|---|
| [LangChain](https://agloom.readthedocs.io/en/latest/integrations/) | Any chat model, tools, and `AgentMiddleware`; agents are `Runnable`s |
| [LangGraph](https://agloom.readthedocs.io/en/latest/integrations/) | Topologies, checkpointers, streaming, and interrupts |
| [MCP](https://agloom.readthedocs.io/en/latest/integrations/mcp/) | Remote tools, resources, and prompts in the capability catalog |
| [A2A](https://agloom.readthedocs.io/en/latest/integrations/a2a/) | Serve Agloom agents and call remote agents |
| [OpenTelemetry and Langfuse](https://agloom.readthedocs.io/en/latest/integrations/observability/) | Traces and metrics over OTLP, Langfuse traces |
| [agentbarrier](https://agloom.readthedocs.io/en/latest/concepts/policies/) | Policy engine behind tool governance: decisions, approvals, idempotent execution, and reconciliation |
| [Ecosystem packages](https://agloom.readthedocs.io/en/latest/integrations/ecosystem/) | Skills, clarifying questions, admission control, tool-output parsing, retrieval-ranked tools, sandboxed commands |
| [Coding agent skills](https://agloom.readthedocs.io/en/latest/integrations/agent-skills/) | Teach your coding agent to build with Agloom |

## Downloads

<p>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520sum%2528count%2529%2520v%2520FROM%2520pypi.pypi_downloads_per_day%2520WHERE%2520project%253D%2527agloom%2527%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=downloads&amp;color=blue&amp;cacheSeconds=3600" alt="Total downloads"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520sum%2528count%2529%2520v%2520FROM%2520pypi.pypi_downloads_per_day%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520date%2520%253E%253D%2520toStartOfWeek%2528today%2528%2529%252C%25201%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=this%20week&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads this week"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520sum%2528count%2529%2520v%2520FROM%2520pypi.pypi_downloads_per_day%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520date%2520%253E%253D%2520toStartOfMonth%2528today%2528%2529%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=this%20month&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads this month"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520sum%2528count%2529%2520v%2520FROM%2520pypi.pypi_downloads_per_day%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520date%2520%253E%253D%2520toStartOfYear%2528today%2528%2529%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=this%20year&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads this year"></a>
</p>
<p>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520arrayStringConcat%2528groupArray%2528concat%2528toString%2528y%2529%252C%2520%2527%253A%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2520v%2520FROM%2520%2528SELECT%2520toYear%2528date%2529%2520y%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day%2520WHERE%2520project%253D%2527agloom%2527%2520GROUP%2520BY%2520y%2520ORDER%2520BY%2520y%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=by%20year&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by year"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253C%2520%2527B%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20A&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: A"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527B%2527%2520AND%2520country_code%2520%253C%2520%2527C%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20B&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: B"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527C%2527%2520AND%2520country_code%2520%253C%2520%2527D%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20C&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: C"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527D%2527%2520AND%2520country_code%2520%253C%2520%2527E%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20D&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: D"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527E%2527%2520AND%2520country_code%2520%253C%2520%2527F%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20E&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: E"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527F%2527%2520AND%2520country_code%2520%253C%2520%2527G%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20F&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: F"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527G%2527%2520AND%2520country_code%2520%253C%2520%2527H%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20G&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: G"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527H%2527%2520AND%2520country_code%2520%253C%2520%2527I%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20H&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: H"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527I%2527%2520AND%2520country_code%2520%253C%2520%2527J%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20I&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: I"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527J%2527%2520AND%2520country_code%2520%253C%2520%2527K%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20J&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: J"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527K%2527%2520AND%2520country_code%2520%253C%2520%2527L%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20K&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: K"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527L%2527%2520AND%2520country_code%2520%253C%2520%2527N%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20L-M&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: L-M"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527N%2527%2520AND%2520country_code%2520%253C%2520%2527Q%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20N-P&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: N-P"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527Q%2527%2520AND%2520country_code%2520%253C%2520%2527R%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20Q&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: Q"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527R%2527%2520AND%2520country_code%2520%253C%2520%2527S%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20R&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: R"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527S%2527%2520AND%2520country_code%2520%253C%2520%2527T%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20S&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: S"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527T%2527%2520AND%2520country_code%2520%253C%2520%2527U%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20T&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: T"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527U%2527%2520AND%2520country_code%2520%253C%2520%2527V%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20U&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: U"></a>
  <a href="https://clickpy.clickhouse.com/dashboard/agloom"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fsql-clickhouse.clickhouse.com%2F%3Fuser%3Ddemo%26query%3DSELECT%2520if%2528count%2528%2529%2520%253D%25200%252C%2520%2527no%2520downloads%2527%252C%2520arrayStringConcat%2528groupArray%2528concat%2528country_code%252C%2520%2527%2520%2527%252C%2520toString%2528c%2529%2529%2529%252C%2520%2527%2520%257C%2520%2527%2529%2529%2520v%2520FROM%2520%2528SELECT%2520country_code%252C%2520sum%2528count%2529%2520c%2520FROM%2520pypi.pypi_downloads_per_day_by_version_by_country%2520WHERE%2520project%253D%2527agloom%2527%2520AND%2520country_code%2520NOT%2520IN%2520%2528%2527%2527%252C%2520%2527None%2527%2529%2520AND%2520country_code%2520%253E%253D%2520%2527V%2527%2520GROUP%2520BY%2520country_code%2520ORDER%2520BY%2520c%2520DESC%252C%2520country_code%2529%2520FORMAT%2520JSON&amp;query=%24.data%5B0%5D.v&amp;label=countries%20V-Z&amp;color=blue&amp;cacheSeconds=3600" alt="Downloads by country: V-Z"></a>
</p>

The badges use the [ClickHouse public PyPI dataset](https://clickpy.clickhouse.com/dashboard/agloom).
The dataset refreshes daily, so counts may be about a day behind. Shields
caches badge images for up to an hour, and GitHub may cache them longer. Weeks
start on Monday in UTC. Country badges exclude missing country codes. Explore
interactive charts on the
[ClickPy dashboard](https://clickpy.clickhouse.com/dashboard/agloom).

## Learn more

- [Documentation](https://agloom.readthedocs.io/en/latest/): concepts, guides, and integrations.
- [Examples](https://agloom.readthedocs.io/en/latest/examples/): 46 runnable scripts and seven reference
  applications built with FastAPI and React.
- [API reference](https://agloom.readthedocs.io/en/latest/api/): every public class and function.
- [Changelog](https://github.com/smuniharish/agloom/blob/master/CHANGELOG.md),
  [security policy](https://github.com/smuniharish/agloom/blob/master/SECURITY.md),
  and [contributing guide](https://github.com/smuniharish/agloom/blob/master/CONTRIBUTING.md).

## License

Agloom is released under the
[Apache License 2.0](https://github.com/smuniharish/agloom/blob/master/LICENSE).
Created by S Muni Harish.
