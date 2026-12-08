# Security

Agloom runs inside your application and treats model output as untrusted. Its
controls are enforced in code, between the model and every tool, not
requested in prompts. This page lists what the library protects by default and
what a deployment must still decide.

## Built in

- **Policy enforcement.** A [`PolicyManager`](../api/policy.md#agloom.PolicyManager)
  checks every tool call against an agentbarrier policy before the tool runs,
  including tools contributed by middleware and calls your code makes with
  `execute_capability`. Arguments are validated against the tool's schema
  first, so rules judge exactly the values the tool receives. Rules are
  ordered, the first match wins, and calls no rule allows are denied. Tools
  the policy denies for every call are never offered to the model. See
  [Policies and approvals](../concepts/policies.md).
- **Approvals.** Rules can require a human decision, made in agentbarrier
  rather than by the agent, and bound to the exact tool call and arguments.
  A rejected or expired approval fails closed.
- **Idempotent side effects.** Consequential tools are claimed with a
  business idempotency key and run at most once automatically, so retries,
  replays, and resumes return the recorded result. When a consequential tool raises, or the process dies
  while it runs, the action is held for operator reconciliation instead of
  being repeated. Every action and reconciliation leaves a hash-chained audit
  receipt. An external effect happens exactly once only when the downstream
  operation is idempotent on the same key. See
  [Execution guarantees](../concepts/policies.md#execution-guarantees).
- **Checkpoint authorization.** A checkpointer cannot be configured without an
  authorizer (`CheckpointConfig(authorizer=...)`). Every invocation, stream, resume, and state read
  must name a `thread_id` the authorizer accepts, so one caller cannot read or
  resume another caller's thread.
- **Prompt-injection hygiene.** Trusted instructions come only from
  `system_prompt`, your topology configuration, and the skills registered in
  the `SkillManager` you give `SkillsMiddleware`. Input messages may contain
  only user and assistant turns. Task-analysis notes, loop feedback, and human
  feedback are passed to the model as labelled data, never as system
  instructions, and analysis can never grant a capability. `SkillsMiddleware`
  uses the user's message only to select registered skills; the message, tool
  results, and other content are never copied into the system message.
- **Fail-closed A2A.** The A2A executor rejects unauthenticated callers before
  the agent runs, and each conversation runs on a thread derived from the
  tenant, the caller, and the A2A context, so callers never share
  checkpoints. See [Authentication and authorization](../integrations/a2a.md#authentication-and-authorization).
- **Bounded execution.** Recursion depth, child executions, parallel fan-out,
  plan length, handoffs, wall-clock time, loop iterations, active duration,
  and tool calls are bounded by validated limits, and agents can be cancelled
  cooperatively. See [Execution limits and recursion](../concepts/limits.md).
- **No credentials in Agloom.** Agloom never reads or stores credentials;
  model clients, stores, and observers obtain them from your environment or
  secret manager. Runtime event payloads never contain prompts, tool
  arguments, or credentials.

## Your responsibilities

| Area | What to do |
| --- | --- |
| Users and threads | Authenticate users and authorize thread ownership in your `CheckpointConfig(authorizer=...)`. |
| Policies | Give every tool the narrowest policy it needs, and test it; see [Write policies](../guides/writing-policies.md#test-the-rules). |
| Side effects | Declare side-effecting tools consequential, with an idempotency key that identifies the real-world action. |
| Execution and files | Isolate code execution and file access in sandboxes. |
| Untrusted content | Treat tool results, retrieved content, and MCP servers as untrusted. Capability routing is not an authorization mechanism; the policy is. |
| Skills | Skill instructions become system instructions. Register only reviewed skills in the `SkillManager` you give `SkillsMiddleware`, never content from end users, external sources, or tool output; use discovery filters to limit what an agent can select. |
| A2A | Mount the handler behind authentication middleware, and pass `authorize=` to restrict which callers may use the agent. Use `allow_anonymous=True` only for trusted, private deployments. |
| Traces | Callback-based observers, such as Langfuse, can record prompts and tool arguments; apply your data-handling rules to them. |
| Dependencies | Keep dependencies up to date, and pin versions in your application. |

The [production checklist](../guides/production.md#production-checklist)
turns these into deployment steps.

## Build verification

Every change is checked in GitHub Actions: lint and type checks, the test suite
on Python 3.12, 3.13, and 3.14 with 100% branch coverage, a strict documentation
build, and a package build. The built wheel and sdist must match an explicit
inventory: the package, tests, and release documents, with no caches, build
outputs, environment or credential files, or repository-only content, and with
consistent metadata and verified wheel hashes. The wheel is then installed into
a clean environment and imported from outside the repository.

## Reporting a vulnerability

Report vulnerabilities privately with GitHub's **Report a vulnerability** form,
as described in the repository's
[security policy](https://github.com/smuniharish/agloom/blob/master/SECURITY.md).
Do not open a public issue.
