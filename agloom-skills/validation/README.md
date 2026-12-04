# Validating the Agloom skills

The `agloom` and `agloom-extend` skills are validated in three ways:
automated checks on every change, evaluations against real tasks, and a
review of every claim against its source.

## Automated checks

Run from the repository root:

```bash
uv run pytest tests/test_skill.py --no-cov
uvx --from skills-ref agentskills validate agloom-skills/skills/agloom
uvx --from skills-ref agentskills validate agloom-skills/skills/agloom-extend
```

`tests/test_skill.py` runs offline with the rest of the test suite. For both
skills it checks that:

- the frontmatter passes `skills-ref`. `name` matches the directory, the
  description starts with "Use this skill when" and names what not to use it
  for, `license` is `Apache-2.0`, and `metadata.version` equals the package
  version;
- `SKILL.md` has fewer than 500 lines and links every reference;
  `references/` is one level deep, and every relative link resolves;
- `SKILL.md` mentions every bundled script and asset;
- `evals/evals.json` and `evals/trigger_queries.json` are well formed. The
  trigger queries are balanced, split into training and validation sets, and
  no query triggers both skills;
- the skills CLI discovers both skills through `skills.sh.json`.

It also runs the bundled code:

- `agloom/scripts/verify_setup.py` passes, with warnings treated as errors,
  prints valid JSON with `--json`, and requires exactly the package's core
  dependency ranges;
- `agloom/assets/test_policy_rules.py` passes;
- the `agloom-extend` observer and loop evaluator templates pass their tests;
- `agloom-extend/scripts/check_extension.py` handles four cases:
    - it passes the observer and evaluator templates;
    - it passes a correct capability filter;
    - it names the promise a broken observer violates;
    - it exits with code 2 for a factory it can't load.

## Evaluations

Each skill has an `evals/` folder, in the format described in
[Evaluating skills](https://agentskills.io/skill-creation/evaluating-skills):

- `evals.json`: realistic tasks with input files, an expected result, and
  assertions a grader can verify.
- `trigger_queries.json`: 10 requests that should load the skill and 10 near
  misses that shouldn't, split 12/8 into training and validation.

| Skill | Tasks |
| --- | --- |
| `agloom` | Move a LangChain support agent to Agloom with approvals, denials, and exactly-once refunds; stop a loop that always runs to its budget; fix MCP registration after mcp-capability-router 3; set up Langfuse with the extra |
| `agloom-extend` | Write a non-blocking observer for a slow audit service; write a deterministic loop evaluator for generated SQL; fix a capability filter that depends on global request state |

To evaluate a change:

1. Copy each task's input files into fresh workspaces, one with the skill and
   one without.
2. Run each task in a new agent session. The session without the skill can
   read the installed package but not the skill, the docs, or the
   repository's source.
3. Grade every assertion as passed or failed, with the evidence. Record time
   and tool calls.
4. Compare the two variants. Change the skill where the agent went wrong with
   it, or where it did no better than without it, then run the evaluation
   again.

Keep workspaces and benchmark files out of the repository. No evaluation run
has been recorded for agloom 3.0.0 yet; add the results table here after the
first run.

## Source review

Automated checks can't tell whether guidance is correct. For every change,
check each snippet and claim against its source:

| Claim area | Source of truth |
| --- | --- |
| Public imports, signatures, and the package version | [`src/agloom/__init__.py`](../../src/agloom/__init__.py), [`pyproject.toml`](../../pyproject.toml), and the [API reference](../../docs/api/index.md) |
| `create_agent` arguments and defaults | [`src/agloom/agent/factory.py`](../../src/agloom/agent/factory.py) and [configuration](../../docs/getting-started/configuration.md) |
| Execution selection and topologies | [`src/agloom/strategy/`](../../src/agloom/strategy/), [`src/agloom/topology/`](../../src/agloom/topology/), and [topologies](../../docs/guide/concepts/topologies.md) |
| Policies, approvals, and exactly-once tools | [`src/agloom/policy/`](../../src/agloom/policy/) and [policies](../../docs/guide/concepts/policies.md) |
| Loop Engineering and its contracts | [`src/agloom/loop/`](../../src/agloom/loop/) and [Loop Engineering](../../docs/guide/concepts/loop-engineering.md) |
| Capabilities and MCP | [`src/agloom/capabilities/`](../../src/agloom/capabilities/) and [capabilities](../../docs/guide/concepts/capabilities.md) |
| Observers and events | [`src/agloom/observability/`](../../src/agloom/observability/) and [observability](../../docs/guide/concepts/observability.md) |
| Working patterns | [`examples/`](../../examples/) and [`tests/`](../../tests/) |

If a behavior has no implementation, test, or documentation, leave it out of
the skill rather than infer it.

## Routing matrix

Check that the descriptions send each task to the right skill:

| Task | Skill | Route | Avoids |
| --- | --- | --- | --- |
| "Let the agent choose how to run each task." | `agloom` | Omit `pattern`; automatic selection. | Pinning a topology without a reason. |
| "Only allow Planner or Supervisor." | `agloom` | `TopologyConfig(pattern=["planner", "supervisor"])`, an allow-list. | Treating the list as a composition. |
| "Run ReAct, then Reflection." | `agloom` | `TopologyConfig(pattern="hybrid", composition=[...])`. | Chaining two agents by hand. |
| "Require approval for refunds over 100." | `agloom` | A `REQUIRE_APPROVAL` rule, a consequential tool, a checkpointer. | Approval prompts inside the tool. |
| "Iterate until the report is complete." | `agloom` | `LoopPolicy(max_iterations=...)` with an evaluator. | Unbounded `while` loops around `invoke`. |
| "Add MCP tools from our server." | `agloom` | `RegisterServerRequest` with `RefreshPolicy(on_register=True)` and async APIs. | `register_mcp` from router 2.x. |
| "Ship Agloom events to our audit service." | `agloom-extend` | The observer template, its tests, and `check_extension.py`. | Network calls inside `on_event`. |
| "Complete the loop when the SQL validates." | `agloom-extend` | The loop evaluator template and its tests. | Model calls in a deterministic check. |
| "Hide admin tools from tenant users." | `agloom-extend` | A `CapabilityFilter`, plus policy rules for access. | Relying on the filter as the only boundary. |
| "Debug a plain LangGraph graph that doesn't use Agloom." | Neither | General LangGraph guidance. | Adding Agloom where it isn't used. |
