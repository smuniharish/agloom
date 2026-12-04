# Agent skills

Agent skills give coding assistants accurate, current guidance for the
packages Agloom builds on. They are development aids only: none is a runtime
dependency, and none is installed with the `agloom` package.

## Project skills

Agloom ships its own skills in
[`agloom-skills/`](https://github.com/smuniharish/agloom/tree/master/agloom-skills).
They cover what upstream skills cannot: Agloom's public API and behavior.

| Skill | Purpose | Verification |
|---|---|---|
| `agloom` | Building, configuring, debugging and testing applications with `create_agent`: topologies, recursion, capability routing, MCP, policies, approvals, Loop Engineering and A2A | Trigger and task evals in `evals/`; `scripts/verify_setup.py` checks the installed dependency ranges and is covered by the test suite |
| `agloom-extend` | Writing extensions: observers, loop evaluators and controllers, capability routers, strategies | Evals in `evals/`; `scripts/check_extension.py` and template tests |

## Vendored upstream skills

These skills are copied unchanged from their maintainers' repositories into
[`.github/skills/`](https://github.com/smuniharish/agloom/tree/master/.github/skills),
pinned to a commit, with the upstream license beside each one.

| Skill | Purpose | Source and commit | License | Used for |
|---|---|---|---|---|
| `langchain-build-agent` | Current LangChain, LangGraph and Deep Agents guidance | `langchain-ai/langchain-skills@6c72e573` | MIT | Agent construction and middleware |
| `uv` | Projects, lockfiles, scripts and tools with uv | `astral-sh/agent-plugins@5909ea5a` | MIT or Apache-2.0 | Dependency and lockfile work |
| `a2ui` | Agent-generated UI with A2UI renderers and the agent SDK | `google/A2UI@53a93134` | Apache-2.0 | A2UI Support Desk |
| `ag-ui-a2ui-integration` | AG-UI transport and A2UI rendering over AG-UI | `ag-ui-protocol/ag-ui@54e41f73` | MIT | AG-UI Incident Console event and run-boundary rules |
| `playwright-cli` | Browser automation and Playwright tests | `microsoft/playwright@99838c16` | Apache-2.0 | Visual verification of the reference applications |
| `playwright-component-testing` | Component tests with Playwright story galleries | `microsoft/playwright@99838c16` | Apache-2.0 | Frontend component tests |
| `mcp-builder` | Designing MCP servers and tools | `anthropics/skills@c82f95bc` | See its `LICENSE.txt` | MCP capability work |

`mcp-builder` is vendored without its `scripts/` directory, which calls a
hosted model API and starts MCP servers.

## Review before vendoring

Each vendored skill was read in full before it was added. The review covered
the source repository and maintainer, the license, every script and
reference, instructions that conflict with this repository, prompt
injection, unsafe commands, hidden Unicode, and embedded credentials. Only
illustrative placeholders, such as example passwords in documentation
snippets, were found.

Skills that were reviewed and not vendored:

| Skill | Reason |
|---|---|
| OpenUI (`thesysdev/skills@288f905b`) | The repository has no license. It is read at its pinned URL instead of copied. |
| `webapp-testing` | Runs commands through a shell and overlaps with the Playwright skills. |
| `a2a-cli` | Covers a CLI only, and its plugin installs hooks. |
| Legacy LangChain and LangSmith skills | Superseded by `langchain-build-agent` or specific to a hosted service. |

No official skill was found for Podman, Zensical, OpenTelemetry, the Python
`a2a-sdk`, or the AG-UI Python SDK and `@ag-ui/client`. Work in those areas
follows the official documentation and the installed package sources.

## Updating a skill

Copy the skill directory from the upstream repository at a new commit,
keep its license file, review the changes as described above, and update the
commit in this table.
