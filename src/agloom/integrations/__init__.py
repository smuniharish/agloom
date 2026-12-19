"""Integrations with the Agloom ecosystem packages.

Each integration plugs an application-owned ecosystem component into an
existing `AgentConfig` extension point:

| Package | Integration | Extension point |
| --- | --- | --- |
| agskillmanager | `SkillsMiddleware` | `middleware=` |
| isolattice | `sandbox_tool` | `tools=` |
| retrievalloom | `RetrievalLoomCapabilityRouter` | `CapabilityConfig.router` |
| sufficiency-engine | `SufficiencyMiddleware` | `middleware=` |
| resourcera | `ResourceAdmissionMiddleware` | `middleware=` |
| parsefabric | `ToolOutputParsingMiddleware` | `middleware=` |
| contextsage | `context_middleware` | `middleware=` |
| behaviorweave | `behavior_middleware` | `middleware=` |

Integrations are imported on first use, so an application only loads the
ecosystem packages it uses.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agloom.integrations.middleware import (
        BehaviorMiddlewareConfig,
        ContextMiddlewareConfig,
        behavior_middleware,
        context_middleware,
    )
    from agloom.integrations.parsing import (
        ToolOutputParsingConfig,
        ToolOutputParsingMiddleware,
    )
    from agloom.integrations.resources import (
        ResourceAdmissionConfig,
        ResourceAdmissionMiddleware,
    )
    from agloom.integrations.retrieval import (
        RetrievalLoomCapabilityRouter,
        RetrievalLoomRouterConfig,
    )
    from agloom.integrations.sandbox import (
        SandboxCommand,
        SandboxToolConfig,
        sandbox_tool,
    )
    from agloom.integrations.skills import SkillsMiddleware, SkillsMiddlewareConfig
    from agloom.integrations.sufficiency import (
        SufficiencyMiddleware,
        SufficiencyMiddlewareConfig,
    )

MODULES = {
    "BehaviorMiddlewareConfig": "middleware",
    "ContextMiddlewareConfig": "middleware",
    "ResourceAdmissionConfig": "resources",
    "ResourceAdmissionMiddleware": "resources",
    "RetrievalLoomCapabilityRouter": "retrieval",
    "RetrievalLoomRouterConfig": "retrieval",
    "SandboxCommand": "sandbox",
    "SandboxToolConfig": "sandbox",
    "SkillsMiddleware": "skills",
    "SkillsMiddlewareConfig": "skills",
    "SufficiencyMiddleware": "sufficiency",
    "SufficiencyMiddlewareConfig": "sufficiency",
    "ToolOutputParsingConfig": "parsing",
    "ToolOutputParsingMiddleware": "parsing",
    "behavior_middleware": "middleware",
    "context_middleware": "middleware",
    "sandbox_tool": "sandbox",
}

__all__ = [
    "BehaviorMiddlewareConfig",
    "ContextMiddlewareConfig",
    "ResourceAdmissionConfig",
    "ResourceAdmissionMiddleware",
    "RetrievalLoomCapabilityRouter",
    "RetrievalLoomRouterConfig",
    "SandboxCommand",
    "SandboxToolConfig",
    "SkillsMiddleware",
    "SkillsMiddlewareConfig",
    "SufficiencyMiddleware",
    "SufficiencyMiddlewareConfig",
    "ToolOutputParsingConfig",
    "ToolOutputParsingMiddleware",
    "behavior_middleware",
    "context_middleware",
    "sandbox_tool",
]


def __getattr__(name: str) -> Any:
    module = MODULES.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f"{__name__}.{module}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """Discover public integration names without loading their dependencies."""
    return sorted(globals().keys() | set(__all__))
