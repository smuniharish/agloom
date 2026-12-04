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
    from agloom.integrations.middleware import behavior_middleware, context_middleware
    from agloom.integrations.parsing import ToolOutputParsingMiddleware
    from agloom.integrations.resources import ResourceAdmissionMiddleware
    from agloom.integrations.retrieval import RetrievalLoomCapabilityRouter
    from agloom.integrations.sandbox import SandboxCommand, sandbox_tool
    from agloom.integrations.skills import SkillsMiddleware
    from agloom.integrations.sufficiency import SufficiencyMiddleware

MODULES = {
    "ResourceAdmissionMiddleware": "resources",
    "RetrievalLoomCapabilityRouter": "retrieval",
    "SandboxCommand": "sandbox",
    "SkillsMiddleware": "skills",
    "SufficiencyMiddleware": "sufficiency",
    "ToolOutputParsingMiddleware": "parsing",
    "behavior_middleware": "middleware",
    "context_middleware": "middleware",
    "sandbox_tool": "sandbox",
}

__all__ = [
    "ResourceAdmissionMiddleware",
    "RetrievalLoomCapabilityRouter",
    "SandboxCommand",
    "SkillsMiddleware",
    "SufficiencyMiddleware",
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
