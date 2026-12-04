# Agloom Agent Skills

This directory distributes two Agent Skills that teach coding agents to use
the `agloom` package correctly. They are not part of the Python package and
add no runtime behavior.

| Skill | Use it to |
| --- | --- |
| [`agloom`](skills/agloom/SKILL.md) | Build with Agloom: `create_agent`, execution selection and topologies, policies and approvals, Loop Engineering, MCP and ecosystem integrations, persistence, observability, and troubleshooting |
| [`agloom-extend`](skills/agloom-extend/SKILL.md) | Extend Agloom: write an `Observer`, a loop evaluator, observer, or controller, a `CapabilityFilter` or router, a `Strategy`, or a topology builder |

Install both with the [skills CLI](https://github.com/vercel-labs/skills),
which finds them through [`skills.sh.json`](../skills.sh.json):

```bash
npx skills add smuniharish/agloom                     # both
npx skills add smuniharish/agloom --skill agloom      # one
```

Other ways to install are in the
[documentation](https://agloom.readthedocs.io/en/latest/integrations/agent-skills/install/).

## Layout

Each skill follows the [Agent Skills specification](https://agentskills.io/specification):

```text
skills/<skill>/
??? SKILL.md      # frontmatter, workflow, rules, gotchas, links to every file
??? references/   # focused documents, one level deep, read only when a task needs them
??? scripts/      # offline checks with --help, --json, and meaningful exit codes
??? assets/       # templates the agent copies into the project, each with its tests
??? evals/        # evals.json, trigger_queries.json, and the input files they use
```

| Skill | Scripts | Assets |
| --- | --- | --- |
| `agloom` | `verify_setup.py`: Python, the agloom release, every core dependency range, and a ReAct run, a policy decision, and a loop with a scripted model | `test_policy_rules.py` |
| `agloom-extend` | `check_extension.py`: checks an observer, loop evaluator, or capability filter against the promises Agloom relies on | `observer_template.py`, `test_observer.py`, `loop_evaluator_template.py`, `test_loop_evaluator.py`, `scripted_model.py` |

Every Agent Skills host reads the same directories, so there is no separate
copy for Claude Code, Codex, Cursor, or GitHub Copilot.

## Format

- `name` matches the directory. The `description` starts with "Use this skill
  when", names near misses, and hands over to the other skill where they
  meet.
- `license`, `compatibility`, and `metadata.version` are set. The version
  equals the `agloom` release the skill describes.
- `SKILL.md` stays short and links every reference with the task that needs
  it. Scripts and assets are referenced by paths relative to the skill
  directory.

## Maintaining the skills

When the public API or documented behavior changes:

1. Update the affected skill, and `metadata.version` in both skills with each
   release.
2. Update `REQUIRED` in `agloom/scripts/verify_setup.py` when a core
   dependency range changes.
3. Check every changed snippet and claim against the code, tests, or
   documentation. Leave out anything that is not implemented.
4. Add or update an eval when the change affects what an agent should do.
5. Run the checks in [`validation/README.md`](validation/README.md).

The skills are covered by the repository's Apache License 2.0; see
[LICENSE](../LICENSE).
