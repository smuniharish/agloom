# Policies and approvals

A prompt can ask a model to be careful. A policy decides whether the action
may run. Configure a [`PolicyManager`](../api/policy.md#agloom.PolicyManager)
when an agent can read sensitive data, change shared state, or call an
external service.

![Policy enforcement](../assets/diagrams/policy-enforcement-light.png#only-light)
![Policy enforcement](../assets/diagrams/policy-enforcement-dark.png#only-dark)

## The policy model

Define an ordered, versioned set of rules in Python or JSON. A rule can
match a tool name or pattern and conditions on its validated arguments. The
first matching rule wins; unmatched calls are denied by default.

| Decision | What happens |
| --- | --- |
| Allow | The call can run. |
| Deny | The tool does not run. The agent raises a policy error or returns a tool error the model can act on, depending on `on_denied`. |
| Require approval | The tool cannot run until an authorized reviewer approves the specific action. |

For example, allow order lookups, require approval for a large refund, and
deny refunds to closed accounts. Put the specific denial before the refund
approval and allow rules. Use [Write policies](../guides/writing-policies.md)
for the configuration and test cases.

## Approvals

Declare a tool with side effects as **consequential** and give it a business
idempotency key, such as a refund request ID. Approval rules apply only to
consequential tools. The approval covers the validated arguments, not just
the tool name.

1. A checkpointed run pauses and returns an
   [`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused) interrupt
   identifying the pending action.
2. Your application authenticates the reviewer and records a decision in
   agentbarrier. A message from the model or user is not reviewer approval.
3. Resume the same authorized thread. An approved action may run; a rejected
   or expired approval cannot authorize it.

Without a checkpointer, your code receives the pending approval error but
has no suspended graph to resume. See [Human-in-the-loop and resume](../guides/human-in-the-loop.md#policy-approvals).

## Failures and reconciliation

If a consequential tool starts but its outcome cannot be established, Agloom
does not retry it automatically. Check the external system before continuing:

- **Effect confirmed:** record the proven result. The next call replays that
  result without running the tool.
- **No effect confirmed:** record that it did not commit. The next call can
  run, after fresh approval if required.
- **Still unknown:** leave the action unresolved. Retrying could repeat an
  effect that already happened.

A checkpointed run pauses for reconciliation. Direct capability calls and
runs without a checkpointer return an `ActionOutcomeUnknown` error. See
[reconciliation and resume](../guides/human-in-the-loop.md#reconciliations)
and the [PostgreSQL policy example](../examples/index.md#policies-capabilities-and-composition).

## Execution guarantees

- Agloom checks arguments before running governed tools, including tools from
  middleware and MCP. It applies the same policy to explicit
  `execute_capability` and `aexecute_capability` calls.
- A consequential call replays its recorded result for the same key and
  arguments. Reusing a key with different arguments is refused. Workers
  that can run the same action must share a durable policy store.
- A policy store keeps actions, approvals and audit records. A checkpointer
  keeps graph state. Durable policy storage does not make an in-memory
  checkpoint recoverable after a restart.
- Agloom cannot guarantee exactly-once effects in a remote service. Use the
  same idempotency key in a downstream system that honors it, and reconcile
  uncertain results from evidence.
- [Capability routing](capabilities.md#routing) limits what is offered to
  the model; it is not authorization. Provider-hosted tools run outside
  Agloom's enforcement boundary. See
  [provider-native tools](../guides/writing-policies.md#provider-native-tools).

Use SQLite for local or single-node policy storage, or the PostgreSQL store
from `agloom[postgres]` when workers must share policy state across hosts.
Scope actions to the agent and tenant, and derive the requesting identity
from your authenticated application. For configuration, direct operations
and audit events, see the [policy API reference](../api/policy.md).
