# Coding agent skills

Agloom publishes two [Agent Skills](https://agentskills.io/) that teach coding
agents, such as Claude Code, Codex, Cursor, and GitHub Copilot, to work with
Agloom correctly. The skills are guidance for your coding agent; they are not
part of the Python package and add nothing to your application at run time.

| Skill | Use it to |
| --- | --- |
| [agloom](agloom.md) | Build with Agloom: `create_agent`, execution selection and topologies, policies and approvals, Loop Engineering, MCP, A2A, and ecosystem integrations, persistence, streaming, observability, testing, and troubleshooting |
| [agloom-extend](agloom-extend.md) | Extend Agloom: write and test an `Observer`, a loop evaluator, observer, or controller, a `CapabilityFilter` or router, a `Strategy`, or a topology builder |

Both skills live in the repository under
[`agloom-skills/skills`](https://github.com/smuniharish/agloom/tree/master/agloom-skills/skills)
and follow the [Agent Skills specification](https://agentskills.io/specification):
a `SKILL.md` with `name` and `description` frontmatter, plus reference files,
scripts, and assets that the agent opens only when a task needs them. One copy
serves every compatible coding agent.

## Install

```bash
npx skills add smuniharish/agloom                     # both skills
npx skills add smuniharish/agloom --skill agloom      # one skill
```

Manual installation for each coding agent and the setup check are on the
[Install](install.md) page.

## Use the skills

Coding agents activate a skill from its description when a task matches, for
example "add a refund approval policy to this Agloom agent" (agloom) or "write
an observer that ships Agloom events to our audit service" (agloom-extend).
Most agents also let you invoke a skill explicitly, typically as `/agloom` or
`/agloom-extend` (`$agloom` in Codex).

The skills are versioned with the library. When you upgrade Agloom, update the
installed skills too; see [Install](install.md#update). How the skills are
tested is described in [Evaluation](evaluation.md).
