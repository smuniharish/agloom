"""Service fleet data, the operations tools the agent may call, and their policy."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Literal

from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
)
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

DATA = Path(__file__).with_name("data") / "services.json"
MAX_REPLICAS = 12
POLICY_VERSION = "incident-console-v1"


class Service(BaseModel):
    name: str
    environment: Literal["production", "staging"]
    owner: str
    version: str
    previous_version: str
    replicas: int = Field(ge=1)
    health: Literal["healthy", "degraded", "recovering"]
    error_rate: float = Field(ge=0)
    p95_ms: int = Field(ge=0)
    deployed_at: str
    logs: list[str]

    def summary(self) -> dict[str, Any]:
        return self.model_dump(exclude={"logs"})


class Fleet:
    """Thread-safe service fleet; changes are idempotent per change ID."""

    def __init__(self, path: Path = DATA) -> None:
        self._lock = threading.Lock()
        raw = json.loads(path.read_text(encoding="utf-8"))
        self._services = {item["name"]: Service.model_validate(item) for item in raw}
        self._changes: dict[str, dict[str, Any]] = {}

    def services(self) -> list[Service]:
        with self._lock:
            return [
                service.model_copy(deep=True) for service in self._services.values()
            ]

    def environment(self, environment: str) -> list[str]:
        return [s.name for s in self.services() if s.environment == environment]

    def get(self, name: str) -> Service:
        with self._lock:
            service = self._services.get(name)
            if service is None:
                raise ValueError(f"Unknown service: {name}")
            return service.model_copy(deep=True)

    def changes(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._changes.values())

    def snapshot(self) -> dict[str, Any]:
        """The AG-UI shared state shown by the console."""
        return {
            "services": [service.summary() for service in self.services()],
            "changes": self.changes(),
        }

    def _apply(
        self, change_id: str, name: str, action: str, **fields: Any
    ) -> dict[str, Any]:
        with self._lock:
            if change_id in self._changes:
                return self._changes[change_id]
            service = self._services.get(name)
            if service is None:
                raise ValueError(f"Unknown service: {name}")
            for key, value in fields.items():
                setattr(service, key, value)
            receipt = {
                "change_id": change_id,
                "service": service.name,
                "action": action,
                "version": service.version,
                "replicas": service.replicas,
                "health": service.health,
            }
            self._changes[change_id] = receipt
            return receipt

    def rollback(self, change_id: str, name: str, reason: str) -> dict[str, Any]:
        service = self.get(name)
        if service.version == service.previous_version:
            raise ValueError(f"{service.name} has no previous version to roll back to")
        receipt = self._apply(
            change_id,
            name,
            "rollback",
            version=service.previous_version,
            health="recovering",
            error_rate=0.004,
            p95_ms=320,
        )
        return {**receipt, "reason": reason}

    def scale(
        self, change_id: str, name: str, replicas: int, reason: str
    ) -> dict[str, Any]:
        if not 1 <= replicas <= MAX_REPLICAS:
            raise ValueError(f"Replicas must be between 1 and {MAX_REPLICAS}")
        return {
            **self._apply(change_id, name, "scale", replicas=replicas),
            "reason": reason,
        }


def make_tools(fleet: Fleet) -> list[BaseTool]:
    @tool
    def list_services() -> str:
        """List every service with its environment, version, health and metrics."""
        return json.dumps([service.summary() for service in fleet.services()])

    @tool
    def search_logs(service: str, contains: str = "") -> str:
        """Return a service's recent log lines, optionally filtered by text."""
        lines = fleet.get(service).logs
        needle = contains.strip().lower()
        return json.dumps([line for line in lines if needle in line.lower()])

    @tool
    def rollback_service(change_id: str, service: str, reason: str) -> str:
        """Roll a service back to its previous version.

        change_id identifies this change, for example CHG-checkout-api-rollback;
        reuse it when retrying so the rollback happens only once.
        """
        return json.dumps(fleet.rollback(change_id, service, reason))

    @tool
    def scale_service(change_id: str, service: str, replicas: int, reason: str) -> str:
        """Set a service's replica count. Reuse change_id when retrying."""
        return json.dumps(fleet.scale(change_id, service, replicas, reason))

    return [list_services, search_logs, rollback_service, scale_service]


def change_policy(production: list[str], staging: list[str]) -> RuntimePolicy:
    """Reads run freely; production changes need review; big scale-ups are denied.

    Changes are allowed only for exact staging service names; any other name
    falls through to the policy's default deny.
    """
    in_production = ArgumentCondition("service", ConditionOperator.IN, list(production))
    in_staging = ArgumentCondition("service", ConditionOperator.IN, list(staging))
    return RuntimePolicy(
        version=POLICY_VERSION,
        rules=(
            PolicyRule(
                "allow service listing", PolicyEffect.ALLOW, tool="list_services"
            ),
            PolicyRule("allow log search", PolicyEffect.ALLOW, tool="search_logs"),
            PolicyRule(
                "deny scaling above the replica limit",
                PolicyEffect.DENY,
                tool="scale_service",
                conditions=(
                    ArgumentCondition("replicas", ConditionOperator.GT, MAX_REPLICAS),
                ),
            ),
            PolicyRule(
                "review production rollbacks",
                PolicyEffect.REQUIRE_APPROVAL,
                tool="rollback_service",
                conditions=(in_production,),
            ),
            PolicyRule(
                "review production scaling",
                PolicyEffect.REQUIRE_APPROVAL,
                tool="scale_service",
                conditions=(in_production,),
            ),
            PolicyRule(
                "allow staging rollbacks",
                PolicyEffect.ALLOW,
                tool="rollback_service",
                conditions=(in_staging,),
            ),
            PolicyRule(
                "allow staging scaling",
                PolicyEffect.ALLOW,
                tool="scale_service",
                conditions=(in_staging,),
            ),
        ),
    )
