# Install

Agloom publishes two skills, each one directory with `SKILL.md` at its root:
[`agloom`](agloom.md) and [`agloom-extend`](agloom-extend.md). Every agent that
supports the [Agent Skills format](https://agentskills.io/specification)
reads the same directories, so there is no separate copy per agent.

## With the skills CLI

The [skills CLI](https://github.com/vercel-labs/skills) finds both skills in
the repository (its `skills.sh.json` points the CLI at `agloom-skills/skills`)
and installs them into the agents you choose:

```bash
npx skills add smuniharish/agloom                         # both skills
npx skills add smuniharish/agloom --skill agloom          # only the core skill
npx skills add smuniharish/agloom --skill agloom-extend   # only the extension skill
```

Follow the CLI's prompts to choose the target agents and scope. Make sure each
whole skill directory is installed, not only `SKILL.md`.

## Manually

Copy each complete skill directory, keeping its name and including `SKILL.md`,
`references/`, `scripts/`, and `assets/`, into one of the locations for your
agent. The
[`agloom`](https://github.com/smuniharish/agloom/tree/master/agloom-skills/skills/agloom)
and
[`agloom-extend`](https://github.com/smuniharish/agloom/tree/master/agloom-skills/skills/agloom-extend)
directories are in the Agloom repository. Their `evals/` folders only test the
skills, so you can leave them out.

=== "Claude Code"

    | Scope | Destination |
    | --- | --- |
    | Current repository | `.claude/skills/<skill>/` |
    | All local projects | `~/.claude/skills/<skill>/` |

    Claude Code detects new skills during a session. It selects a skill when
    the task matches, or invoke it with `/agloom` or `/agloom-extend`.

=== "Codex"

    | Scope | Destination |
    | --- | --- |
    | Current repository | `.agents/skills/<skill>/` |
    | All local projects | `~/.agents/skills/<skill>/` |

    Restart Codex if a skill doesn't appear. Invoke one with `$agloom` or
    `$agloom-extend`.

=== "Cursor"

    | Scope | Destination |
    | --- | --- |
    | Current repository | `.agents/skills/<skill>/` or `.cursor/skills/<skill>/` |
    | All local projects | `~/.agents/skills/<skill>/` or `~/.cursor/skills/<skill>/` |

    Restart Cursor. In Agent chat, type `/` and select the skill, or let
    Cursor activate it from its description.

=== "GitHub Copilot"

    | Scope | Destination |
    | --- | --- |
    | Current repository | `.agents/skills/<skill>/`, `.github/skills/<skill>/`, or `.claude/skills/<skill>/` |
    | All local projects | `~/.agents/skills/<skill>/` or `~/.copilot/skills/<skill>/` |

    In Copilot CLI, start a new session or run `/skills reload`. Name a skill
    with a slash in your prompt, for example `Use /agloom to add a policy`.

=== "Other agents"

    Copy the skill directories into the skills location your agent
    documents. The skills use only standard `SKILL.md` frontmatter, so they
    need no agent-specific adapter.

## Verify

1. Each installed directory is named after its skill (`agloom` or
   `agloom-extend`) and contains `SKILL.md`.
2. Your agent lists the skills, if it has a skill list.
3. From your project's Python environment, the agloom setup check passes:

    ```bash
    python <skills directory>/agloom/scripts/verify_setup.py
    ```

    It prints one `PASS` or `FAIL` line per check (Python, the agloom
    release, each core dependency range, and three scripted behaviors) and
    ends with `All checks passed.` when every check passes. Add `--json` to
    print one JSON object instead.

4. If you installed `agloom-extend`, its observer template keeps every
   promise:

    ```bash
    cd <skills directory>/agloom-extend
    python scripts/check_extension.py observer_template:AuditTrailObserver --path assets
    ```

    ```text
    Checking an observer.
    PASS  observer_is_an_observer
    PASS  observer_accepts_every_event
    PASS  observer_callback_handlers_are_langchain_handlers
    PASS  observer_sees_a_run_in_order
    PASS  observer_flush_and_shutdown_are_idempotent
    All 5 promises hold.
    ```

## Update

The skills are versioned with the library: each skill's `metadata.version`
matches the agloom release it describes. When you upgrade Agloom, update the
installed skills too: rerun the CLI, or replace the copied directories with
the versions from the matching release, then restart or reload your agent.
