# Write policies

This guide shows how to govern an agent's tool calls with a
[`PolicyManager`](../api/policy.md#agloom.PolicyManager): write rules in
Python or JSON, match on arguments, declare tools with side effects so they
run at most once per business key, route approvals to reviewers, and test the rules. Read
[Policies and approvals](../concepts/policies.md) for the model behind it.

**Goal:** an agent whose tools run only when your rules allow them, with
high-impact actions waiting for a human decision.

## Prerequisites

- Agloom installed (agentbarrier, the policy engine, is a dependency). Install
  `agloom[postgres]` for a PostgreSQL policy store.
- An agent with tools; the examples use `lookup_order` and `refund_order`.
- A checkpointer if approvals should pause and resume the run; see
  [Human-in-the-loop and resume](human-in-the-loop.md).

## Write the rules

```python
from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
)

support_policy = RuntimePolicy(
    version="support-2026-10",
    rules=(
        PolicyRule(
            "block refunds to closed accounts",
            PolicyEffect.DENY,
            tool="refund_order",
            conditions=(ArgumentCondition("account.status", ConditionOperator.EQ, "closed"),),
        ),
        PolicyRule(
            "review refunds over 100",
            PolicyEffect.REQUIRE_APPROVAL,
            tool="refund_order",
            conditions=(ArgumentCondition("amount", ConditionOperator.GT, 100),),
            approval_ttl_seconds=3600,
        ),
        PolicyRule("allow small refunds", PolicyEffect.ALLOW, tool="refund_order"),
        PolicyRule("allow read-only tools", PolicyEffect.ALLOW, tool="lookup_*"),
    ),
)
```

- **Order matters.** Rules are evaluated top to bottom and the first match
  wins. Put specific denials first, approvals next, broad allows last.
- **Default deny.** A call that no rule matches is denied, so every tool the
  agent should use needs an allowing or approval rule.
- **Tool globs.** `tool` is a shell-style pattern: `refund_order`, `lookup_*`,
  `crm__*` for every tool of the `crm` MCP server, or `*`.
- **Names and versions.** Rule names must be unique; they appear in denials,
  approvals, and audit receipts. Change `version` whenever the rules change.

### Argument conditions

A rule matches only when all of its conditions hold. Each condition compares
the value at a dotted path of the tool's arguments:

| Operator | Matches when the argument |
| --- | --- |
| `exists` | is present (`value=True`) or absent (`value=False`) |
| `eq`, `ne` | equals or differs from the value |
| `lt`, `le`, `gt`, `ge` | compares to a number or string of the same type |
| `in`, `not_in` | is in, or not in, a list of values |
| `contains` | (a string, list, or object) contains the value |
| `starts_with`, `ends_with` | is a string with that prefix or suffix |

A missing path never matches (except `exists` with `value=False`), and values
of different types never compare, so conditions fail closed.

The policy judges the arguments the tool will actually run with: validated,
converted to the tool's types, and with the default of every argument the model
left out. An optional argument is therefore usually present with the value
`null`. To match calls that set an optional argument, compare its value
instead of testing its presence:

```python
PolicyRule(
    "browser tools never write files",
    PolicyEffect.DENY,
    tool="playwright__*",
    conditions=(ArgumentCondition("filename", ConditionOperator.NE, None),),
)
```

### Rules in JSON

To keep policies in version control and review them like code, use a strict
JSON document with `version`, an optional `default` (`"deny"` unless stated),
and `rules`. Unknown keys are rejected.

```json
{
  "version": "support-2026-10",
  "default": "deny",
  "rules": [
    {
      "name": "review refunds over 100",
      "effect": "require_approval",
      "tool": "refund_order",
      "conditions": [{"path": "amount", "operator": "gt", "value": 100}],
      "approval_ttl_seconds": 3600
    },
    {"name": "allow small refunds", "effect": "allow", "tool": "refund_order"},
    {"name": "allow read-only tools", "effect": "allow", "tool": "lookup_*"}
  ]
}
```

Pass the file path, or an equivalent mapping, as `policy=` (see
[Attach the policy to the agent](#attach-the-policy-to-the-agent)). A file
that cannot be loaded raises
[`ConfigurationError`](../api/errors.md#agloom.ConfigurationError).

??? example "examples/policies/procurement.json"

    ```json
    --8<-- "examples/policies/procurement.json"
    ```

## Declare tools with side effects

Declare every tool with real-world side effects in `consequential=`, mapped to
its business idempotency key: the identity of the action in your domain, not
of the model's call. Consequential tools are durably mediated by agentbarrier:
approvals are bound to the exact arguments, the tool runs at most once per
key, repeats replay its recorded result, and every action has an audit
receipt. Pass the same key to the downstream system so the external effect
is idempotent too; see
[Execution guarantees](../concepts/policies.md#execution-guarantees).

```python
consequential = {
    "refund_order": "request_id",
    "send_email": lambda arguments: f"{arguments['to']}:{arguments['template']}",
}
```

- A string names a string argument of the tool. A callable receives the
  canonical arguments and returns the key. The key must be a non-blank string.
- Calling the tool again with the same key and arguments returns the recorded
  result without running the tool. Reusing a key with different arguments is
  rejected.
- Make the key a natural part of the request (a request id, a message id) and
  say so in the tool's docstring so the model supplies it.
- Consequential tools must return plain, JSON-compatible results (not LangGraph
  `Command`s), because results are recorded for replay.
- Approval rules are valid only for consequential tools. An approval rule that
  matches any other tool fails closed with
  [`PolicyConfigurationError`](../api/errors.md#agloom.PolicyConfigurationError).
- If a consequential tool raises, its outcome is unknown, and agentbarrier
  refuses the same key until an operator reconciles the action. Retry
  transient errors inside the tool, where you know whether the external effect
  happened. See
  [Failures and reconciliation](../concepts/policies.md#failures-and-reconciliation).

## Attach the policy to the agent

```python
from agentbarrier.runtime import SQLiteRuntimeStore
from langgraph.checkpoint.memory import InMemorySaver

from agloom import AgentConfig, CheckpointConfig, PolicyManager, create_agent

policy = PolicyManager(
    policy=support_policy,  # or "policies/support.json"
    store=SQLiteRuntimeStore("agentbarrier.db"),
    consequential=consequential,
    namespace="support-agent",
    organization_id="acme",
)
agent = create_agent(
    AgentConfig(
        model=model,
        tools=[lookup_order, refund_order],
        policy=policy,
        checkpoint=CheckpointConfig(
            checkpointer=InMemorySaver(),
            authorizer=lambda thread_id: thread_id.startswith("acme:"),
        ),
    )
)
```

| `PolicyManager` argument | Purpose |
| --- | --- |
| `policy` | A `RuntimePolicy`, a path to a JSON policy file, or a mapping |
| `store` | The durable agentbarrier store: `SQLiteRuntimeStore` for one node, `PostgresRuntimeStore` for production |
| `consequential` | Tool name to idempotency key selector |
| `namespace`, `organization_id` | The service and tenant that actions are bound to |
| `requested_by` | The requesting service identity recorded on actions |
| `on_denied` | `"raise"` (default) or `"inform_model"`; see [Handle denials](#handle-denials) |
| `observer` | An optional agentbarrier runtime observer |

`create_agent` raises `ConfigurationError` when a name in `consequential=` is
not one of the agent's tools or capabilities (unless an MCP runtime is
configured), or when the policy cannot judge a tool's arguments because the
tool has no usable argument schema. Tools that the policy denies for every
possible call are not offered to the model.

## Decide approvals

When a call matches an approval rule, a checkpointed run pauses and `invoke`
raises [`ExecutionPaused`](../api/errors.md#agloom.ExecutionPaused). The
interrupt value has the `action_id`. Reviewers decide in agentbarrier:

=== "Python"

    ```python
    from agentbarrier import Decision

    from agloom import ExecutionPaused

    config = {"configurable": {"thread_id": "acme:ticket-4711"}}
    try:
        agent.invoke("Refund order A-1042 in full. Use request id R-88.", config)
    except ExecutionPaused as paused:
        action_id = paused.interrupts[0].value["action_id"]
        policy.store.decide(action_id, Decision.APPROVE, decided_by="alice")
        answer = agent.resume(ResumeRequest(config=config))
    ```

=== "CLI"

    ```bash
    agentbarrier approvals list --db agentbarrier.db --status pending
    agentbarrier approvals approve <action-id> --db agentbarrier.db --decided-by alice
    agentbarrier approvals reject <action-id> --db agentbarrier.db --decided-by bob --reason "Duplicate"
    ```

=== "Services"

    agentbarrier also provides an authenticated approval HTTP API
    (`agentbarrier api`), a review dashboard (`agentbarrier dashboard`), and a
    Slack integration (`agentbarrier slack`) that decide the same actions.

After the decision, `agent.resume(ResumeRequest(config=config))` executes an approved call exactly
once; a rejected or expired request fails closed. Set `approval_ttl_seconds`
on approval rules so stale requests expire. For PostgreSQL stores, the CLI
reads the connection string from an environment variable you name:
`--postgres-dsn-env AGENTBARRIER_DSN`.

Without a checkpointer, agentbarrier's `ApprovalRequired` propagates to the
caller instead of pausing.

## Handle denials

With `on_denied="raise"` (the default), a denied call fails the run with
[`PolicyViolationError`](../api/errors.md#agloom.PolicyViolationError); its
`tool_name` and `rule` attributes identify the call and the rule. With
`on_denied="inform_model"`, the model receives the denial as an error tool
result and can try another approach:

```python
policy = PolicyManager(policy=support_policy, store=store, on_denied="inform_model")
```

## Cover middleware and MCP tools

Tools contributed by middleware, such as `write_todos` from LangChain's
`TodoListMiddleware`, are governed by name like your own tools, so allow them
explicitly. MCP tools are named `<server_id>__<tool>`:

```python
PolicyRule("allow planning", PolicyEffect.ALLOW, tool="write_todos")
PolicyRule("allow inventory reads", PolicyEffect.ALLOW, tool="inventory__get_*")
PolicyRule("review stock adjustments", PolicyEffect.REQUIRE_APPROVAL, tool="inventory__adjust_stock")
```

Consequential MCP tools can be declared in `consequential=` by these names even
though they are discovered at run time.

## Provider-native tools

Some model providers run tools themselves, such as hosted web search or code
execution, declared as dictionaries rather than LangChain tools. The provider
executes these calls, so Agloom cannot check their arguments, ask for an
approval, or reconcile their outcome. With a policy, Agloom offers a
provider-native tool only when a rule allows every call of it
unconditionally and it is not declared consequential. Rules match the tool's
`name`, or its `type` when it has no name, so `{"type": "web_search_preview"}`
is governed as `web_search_preview`:

```python
PolicyRule("allow hosted search", PolicyEffect.ALLOW, tool="web_search_preview")
```

Any other provider-native tool, including one that a rule denies, puts behind
an approval, or allows only for some arguments, stops the model call with a
`PolicyConfigurationError` before the model is contacted. Provider-native tools
are never offered when tools are withheld. Declare hosted tools through
`ModelRequest.tools`, not through `model_settings` or independent provider
configuration.

A finite `LoopPolicy.max_tool_calls` (including the default) rejects hosted
tools with `PolicyConfigurationError` **before** the model call. The provider
controls how many calls it runs, so Agloom cannot enforce an exact cap. For
hosted tools, explicitly set `LoopConfig(policy=LoopPolicy(max_tool_calls=None))`.
Agloom then counts the calls reported by the provider for usage reporting,
not enforcement. Prefer a local tool whenever the action needs argument
checks, approvals, idempotent execution, or an exact call limit.

To run application code outside a tool call under the same rules, use
`policy.execute(PolicyExecutionRequest(tool_name=tool_name, arguments=arguments, operation=operation))` (or `aexecute`), or
`agent.execute_capability(CapabilityExecutionRequest(name=name, input=input))` for a registered capability.

## Test the rules

Policies are plain data, so test them without a model:

```python
assert support_policy.evaluate("refund_order", {"amount": 50}).effect is PolicyEffect.ALLOW
assert (
    support_policy.evaluate("refund_order", {"amount": 500}).effect
    is PolicyEffect.REQUIRE_APPROVAL
)
assert support_policy.evaluate("delete_account", {}).effect is PolicyEffect.DENY
assert not policy.visible("delete_account")  # never offered to the model
```

See [Test agents](testing.md) for agent-level tests with a scripted model.

## Expected result

- Allowed calls run normally; denied calls raise `PolicyViolationError` or
  reach the model as an error, depending on `on_denied`.
- Calls that need approval pause the run with an `APPROVAL_INTERRUPT`, and
  resume after a decision.
- Each consequential action runs at most once per idempotency key, and every
  outcome emits a policy event (`ToolCallDenied`, `ApprovalRequired`,
  `ActionExecuted`, `ActionReplayed`, or `ActionFailed`).

## Examples

| Example | Shows |
| --- | --- |
| `examples/40_policy_allow_deny.py` | Allow and deny rules |
| `examples/41_policy_approval.py` | Approvals and resume |
| `examples/42_policy_custom_rules.py` | Argument conditions in a JSON policy |
| `examples/43_policy_mcp.py` | Policies for MCP tools |
| `examples/44_policy_postgres.py` | A PostgreSQL policy store |

??? example "examples/41_policy_approval.py"

    ```python
    --8<-- "examples/41_policy_approval.py"
    ```

## Related

- [Policies and approvals](../concepts/policies.md): the policy model, approvals, and reconciliation.
- [Human-in-the-loop and resume](human-in-the-loop.md): pauses and resume.
- [Deploy to production](production.md): shared PostgreSQL stores and operations.
- [Policy API](../api/policy.md).
