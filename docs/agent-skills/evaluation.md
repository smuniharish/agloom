# Evaluation

A skill is only useful when an agent picks it up for the right task and then
gets that task right. Agloom tests both skills, following the Agent Skills
guidance on
[evaluating skills](https://agentskills.io/skill-creation/evaluating-skills).
The [validation guide](https://github.com/smuniharish/agloom/blob/master/agloom-skills/validation/README.md)
in the repository describes the full workflow.

## Checked on every change

`tests/test_skill.py` runs offline with the rest of the test suite:

```bash
uv run pytest tests/test_skill.py --no-cov
```

For both skills, it checks:

- **Format.** The `skills-ref` reference validator accepts the frontmatter.
  `name` matches the directory, the description starts with "Use this skill
  when" and names what not to use it for, `license` is `Apache-2.0`, and
  `metadata.version` equals the package version.
- **Progressive disclosure.** `SKILL.md` has fewer than 500 lines and links
  every reference; `references/` is one level deep, and every relative link
  resolves.
- **Bundled files.** `SKILL.md` mentions every script and asset, so the agent
  can find it.
- **Evals.** `evals/evals.json` and `evals/trigger_queries.json` are well
  formed. The trigger queries are balanced, split into training and
  validation sets, and no query triggers both skills.
- **Discovery.** The skills CLI finds both skills through `skills.sh.json`.

It also runs the bundled code:

- `verify_setup.py` passes with warnings treated as errors, prints valid JSON
  with `--json`, and requires exactly the package's core dependency ranges.
- The `agloom` policy template, `test_policy_rules.py`, passes.
- The `agloom-extend` observer and loop evaluator templates pass their tests.
- `check_extension.py` passes both templates and a correct capability filter,
  names the promise a broken observer violates, and exits with code `2` for a
  factory it can't load.

The frontmatter can also be validated on its own:

```bash
uvx --from skills-ref agentskills validate agloom-skills/skills/agloom
uvx --from skills-ref agentskills validate agloom-skills/skills/agloom-extend
```

## Evaluated against real tasks

Each skill has an `evals/` folder:

| File | Contents |
| --- | --- |
| `evals.json` | Realistic tasks, each with input files, the expected result, and assertions a grader can verify |
| `trigger_queries.json` | 20 user requests: 10 that should load the skill and 10 near misses that shouldn't, split 12/8 into training and validation sets |

The tasks cover what agents get wrong without the skill:

| Skill | Tasks |
| --- | --- |
| `agloom` | Move a LangChain support agent to Agloom with approvals, denials, and exactly-once refunds; stop a loop that always runs to its budget; fix MCP registration after mcp-capability-router 3; set up Langfuse with the extra |
| `agloom-extend` | Write a non-blocking observer for a slow audit service; write a deterministic loop evaluator for generated SQL; fix a capability filter that depends on global request state |

To evaluate a change to a skill:

1. Copy each task's input files into fresh workspaces, one with the skill and
   one without.
2. Run each task in a new agent session. The session without the skill can
   read the installed package, but not the skill, the docs, or the
   repository's source.
3. Grade every assertion as passed or failed, with the evidence, and record
   time and tool calls.
4. Compare the two variants. Change the skill where the agent went wrong with
   it, or did no better than without it, then evaluate again.

No evaluation run has been recorded yet; the validation guide will hold the
results table after the first run.

## Reviewed against the source

Automated checks can't tell whether guidance is correct. Every snippet and
claim in a skill is checked against the code, tests, and documentation it
describes, and anything without an implementation, test, or documentation is
left out. The validation guide lists the source of truth for each area, and a
routing matrix that checks each kind of task reaches the right skill.
