# agloom

The `agloom` skill teaches a coding agent to build, configure, debug, and
test applications with Agloom. It covers:

- `create_agent(AgentConfig(...))` and execution selection: DIRECT, the eight
  topologies, pinned topologies, allow-lists, and Hybrid compositions;
- bounded recursion with `ExecutionLimits`;
- capability routing and MCP servers;
- agentbarrier `PolicyManager` rules, approvals, and idempotent consequential tools;
- Loop Engineering with `LoopPolicy` and evaluators;
- checkpointing and resume, streaming, and structured output;
- serving and calling agents over A2A;
- OpenTelemetry (Prometheus through a Collector) and Langfuse observability;
- troubleshooting an agent that pauses, denies a tool, loops too long, or
  fails.

[:material-github: View on GitHub](https://github.com/smuniharish/agloom/tree/master/agloom-skills/skills/agloom){ .md-button }
[:material-download: Install](install.md){ .md-button }

## When the agent uses it

The agent loads the skill when a Python task involves Agloom's
`create_agent`, for example "add a refund approval policy to this Agloom
agent" or "make this agent iterate until the report passes validation".

It hands over to [agloom-extend](agloom-extend.md) for writing a custom
observer, loop evaluator, or capability filter, and it is not meant for plain
LangChain or LangGraph code that does not use Agloom.

## Workflow

The skill gives the agent a checklist to keep current while it works:

```text
- [ ] 1. verify_setup.py passes
- [ ] 2. The create_agent() call and its execution mode are understood
- [ ] 3. Tools are governed by a PolicyManager with explicit rules
- [ ] 4. Persistence, loops, and observers configured as the task needs
- [ ] 5. Behavior proven with a scripted model or the policy test template
- [ ] 6. Project tests and verify_setup.py pass again
```

The agent checks the environment before it changes anything and again when it
finishes. It starts new work from the closest runnable example, puts every
tool behind a `PolicyManager` (the default effect is deny), adds only the
persistence, loops, and observers the task needs, and proves the behavior
offline with a scripted chat model.

## What's inside

```text
agloom/
├── SKILL.md                      # workflow, execution choices, rules, gotchas
├── references/
│   ├── topologies.md             # choosing a topology, breakpoints
│   ├── policy-manager.md         # rules, approvals, consequential tools, reconciliation, MCP policies
│   ├── loop-engineering.md       # LoopPolicy, evaluators, feedback, refresh
│   ├── integrations.md           # MCP, ContextSage, BehaviorWeave, feedback, refresh, agxai, persistence, observers
│   ├── a2a.md                    # serving and calling agents over A2A, OpenTelemetry spans and metrics
│   ├── api.md                    # exact arguments, methods, events, and errors
│   └── troubleshooting.md        # symptoms, causes, fixes
├── scripts/
│   └── verify_setup.py           # offline environment and behavior check
├── assets/
│   └── test_policy_rules.py      # pytest template for an application's policy
└── evals/                        # test tasks and trigger queries
```

The agent always sees the skill's name and description. It reads `SKILL.md`
when a task matches, and opens a reference only when the task needs it, so a
simple task costs little context.

## The setup check

`scripts/verify_setup.py` runs offline in the project's Python environment:
no model provider, network, or credentials. It checks:

- the Python version (3.12 or newer);
- the installed agloom release, and the version range of every core
  dependency;
- three behaviors with a scripted chat model: a ReAct run that calls a tool
  and answers, a policy that allows one tool call and denies one that no rule
  allows, and a loop that stops when the objective is satisfied.

| Option | Effect |
| --- | --- |
| `--json` | Print one JSON object, `{"ok", "summary", "checks"}`, for the agent to parse |

It exits with `0` when every check passes and `1` otherwise. Sample output is
on the [install page](install.md#verify).

## Rules the agent follows

- **Build on LangChain and LangGraph.** Use their models, tools, middleware,
  checkpointers, interrupts, and commands; don't build parallel versions.
- **Never bypass the policy.** Call governed tools through
  `agent.execute_capability`, which enforces the same policy, and never weaken
  a rule to make a test pass.
- **Let failures surface.** Agloom never silently falls back to DIRECT; don't
  catch `AgloomError` just to hide it.
- **Keep secrets out of code**, and import only from the `agloom` package
  root.
