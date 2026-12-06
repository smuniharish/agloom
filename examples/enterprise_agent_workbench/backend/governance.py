"""agentbarrier tool policies shared by the workbench areas."""

from __future__ import annotations

from agentbarrier.runtime import RuntimePolicy, SQLiteRuntimeStore

from agloom import PolicyManager


def read_only_policy(
    policy: RuntimePolicy, *, service_id: str, tenant_id: str
) -> PolicyManager:
    """Govern read-only tools; denied calls are reported to the model."""
    return PolicyManager(
        policy=policy,
        # Read-only calls are checked statelessly; the store records no actions.
        store=SQLiteRuntimeStore(":memory:"),
        namespace=service_id,
        organization_id=tenant_id,
        requested_by=service_id,
        on_denied="inform_model",
    )


def policy_summary(policy: RuntimePolicy) -> dict[str, object]:
    """Publish the policy rules; argument conditions appear only when present."""
    rules: list[dict[str, object]] = []
    for rule in policy.rules:
        summary: dict[str, object] = {
            "name": rule.name,
            "effect": rule.effect.value,
            "tool": rule.tool,
        }
        if rule.conditions:
            summary["conditions"] = [
                {
                    "path": condition.path,
                    "operator": condition.operator.value,
                    "value": condition.value,
                }
                for condition in rule.conditions
            ]
        rules.append(summary)
    return {
        "version": policy.version,
        "default_effect": policy.default_effect.value,
        "rules": rules,
        "consequential_tools": [],
    }
