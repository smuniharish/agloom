"""Capability providers for local tools, application services, and MCP servers."""

from __future__ import annotations

import hashlib
import inspect
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial, wraps
from typing import TYPE_CHECKING, Any, get_type_hints

from langchain_core.tools import BaseTool, StructuredTool
from langchain_core.tools import tool as as_tool

from agloom._asynchrony import async_only
from agloom.capabilities.registry import CapabilityDescriptor, CapabilityKind
from agloom.errors import CapabilityResolutionError, ConfigurationError

if TYPE_CHECKING:
    from mcp_capability_router import MCPRuntime

_TOOL_NAME = re.compile(r"[^A-Za-z0-9_-]+")
_SAFE_PART = re.compile(r"[A-Za-z0-9_-]+")
_MAX_TOOL_NAME = 64
_DIGEST = 12
_DIGEST_SUFFIX = re.compile(r"_[0-9a-f]{12}\Z")


def to_tool(value: BaseTool | Callable[..., Any]) -> BaseTool:
    """Return a LangChain tool for a tool object or a plain annotated function."""
    if isinstance(value, BaseTool):
        return value
    if callable(value):
        return as_tool(value)
    raise ConfigurationError(
        f"tools must be LangChain tools or functions, not {value!r}"
    )


def graph_tool(tool: BaseTool) -> BaseTool:
    """Make partial-backed tools introspectable by LangGraph's ToolNode."""
    if not isinstance(tool, StructuredTool):
        return tool
    updates = {}
    for field in ("func", "coroutine"):
        bound = getattr(tool, field)
        if not isinstance(bound, partial):
            continue
        try:
            updates[field] = _annotated_partial(
                bound, asynchronous=field == "coroutine"
            )
        except (NameError, TypeError, ValueError) as error:
            raise ConfigurationError(
                f"cannot inspect {field} of partial-backed tool {tool.name!r}: {error}"
            ) from error
    return tool.model_copy(update=updates) if updates else tool


def _annotated_partial(
    bound: partial[Any], *, asynchronous: bool
) -> Callable[..., Any]:
    # ToolNode inspects the callable directly, while StructuredTool unwraps a
    # partial once. A function exposes the bound signature and hints to both.
    parameters = inspect.signature(bound).parameters
    source = bound.func
    while isinstance(source, partial):
        source = source.func
    if not (inspect.isroutine(source) or isinstance(source, type)):
        source = source.__call__
    hints = get_type_hints(source, include_extras=True)
    if asynchronous:

        @wraps(bound)
        async def invoke(*args: Any, **kwargs: Any) -> Any:
            return await bound(*args, **kwargs)

    else:

        @wraps(bound)
        def invoke(*args: Any, **kwargs: Any) -> Any:
            return bound(*args, **kwargs)

    invoke.__annotations__ = {
        name: hint
        for name, hint in hints.items()
        if name in parameters or name == "return"
    }
    return invoke


def tool_descriptors(
    tools: Sequence[BaseTool], *, provider: str = "langchain"
) -> tuple[CapabilityDescriptor, ...]:
    """Describe LangChain tools supplied directly or by agent middleware."""
    return tuple(
        CapabilityDescriptor(
            name=tool.name,
            description=tool.description or "",
            kind=CapabilityKind.TOOL,
            value=tool,
            provider=provider,
        )
        for tool in tools
    )


def application_descriptors(
    capabilities: Mapping[str, Any],
) -> tuple[CapabilityDescriptor, ...]:
    """Describe application-owned capability objects."""
    return tuple(
        CapabilityDescriptor(
            name=name,
            description=str(getattr(capability, "description", "") or ""),
            kind=CapabilityKind.APPLICATION,
            value=capability,
            provider="application",
            metadata={"type": type(capability).__name__},
        )
        for name, capability in capabilities.items()
    )


def may_be_mcp_tool_name(name: str) -> bool:
    """Whether `name` has a form `mcp_tool_name` can give an MCP tool."""
    return "__" in name or _DIGEST_SUFFIX.search(name) is not None


def mcp_tool_name(server_id: str, name: str) -> str:
    """Return a deterministic, function-calling-safe name for one MCP tool.

    The name is `<server_id>__<tool>` when that text identifies the pair
    unambiguously: both parts use only letters, digits, `_`, and `-`, the
    server id contains no `__` and does not end with `_`, the tool name does
    not end like a digest (`_` and 12 hexadecimal digits), and the result fits
    in 64 characters. Otherwise, unsupported characters become `_` and a
    digest of the original server id and tool name is appended, so different
    tools never share a name: plain names cannot end like a digest, and digest
    names always do.
    """
    candidate = f"{server_id}__{name}"
    if (
        _SAFE_PART.fullmatch(server_id)
        and _SAFE_PART.fullmatch(name)
        and "__" not in server_id
        and not server_id.endswith("_")
        and not _DIGEST_SUFFIX.search(name)
        and len(candidate) <= _MAX_TOOL_NAME
    ):
        return candidate
    identity = f"{server_id}\0{name}".encode()
    digest = hashlib.sha256(identity).hexdigest()[:_DIGEST]
    readable = _TOOL_NAME.sub("_", candidate).strip("_") or "mcp_tool"
    return f"{readable[: _MAX_TOOL_NAME - _DIGEST - 1]}_{digest}"


@dataclass(frozen=True)
class MCPCapability:
    """Executable handle for one capability discovered by an `MCPRuntime`."""

    runtime: MCPRuntime
    capability_id: str
    capability_type: str
    tool_name: str | None = None

    @async_only
    def invoke(self, arguments: Any = None) -> Any:
        """Reject synchronous execution; MCP capabilities are asynchronous."""
        raise CapabilityResolutionError(
            f"MCP capability {self.capability_id!r} is asynchronous; "
            "use Agent.aexecute_capability"
        )

    async def ainvoke(self, arguments: Any = None) -> Any:
        """Call the tool, read the resource, or render the prompt."""
        from mcp_capability_router import (
            CapabilityRequest,
            ExecuteRequest,
            PromptRequest,
        )

        if self.capability_type == "tool":
            return await self.runtime.execute(
                ExecuteRequest(
                    capability_id=self.capability_id, arguments=arguments or {}
                )
            )
        if self.capability_type == "resource":
            if arguments is not None:
                raise CapabilityResolutionError("MCP resources do not accept arguments")
            return await self.runtime.read_resource(
                CapabilityRequest(capability_id=self.capability_id)
            )
        return await self.runtime.get_prompt(
            PromptRequest(capability_id=self.capability_id, arguments=arguments or {})
        )

    async def as_tool(self) -> BaseTool:
        """Return the LangChain tool that calls this MCP tool."""
        from mcp_capability_router import ToolRequest
        from mcp_capability_router.integrations.langchain import to_langchain_tool

        routed = await self.runtime.tool(
            ToolRequest(capability_id=self.capability_id, name=self.tool_name)
        )
        return to_langchain_tool(routed)


async def mcp_descriptors(runtime: MCPRuntime) -> tuple[CapabilityDescriptor, ...]:
    """Describe the capabilities currently registered in an `MCPRuntime`."""
    descriptors: list[CapabilityDescriptor] = []
    owners: dict[str, str] = {}
    for capability in await runtime.registry.list():
        capability_type = str(capability.type)
        tool_name = (
            mcp_tool_name(capability.server_id, capability.name)
            if capability_type == "tool"
            else None
        )
        name = tool_name or f"mcp:{capability.capability_id}"
        if (
            owners.setdefault(name, capability.capability_id)
            != capability.capability_id
        ):
            raise ConfigurationError(
                f"MCP capabilities {owners[name]!r} and {capability.capability_id!r} "
                f"both map to the name {name!r}"
            )
        aliases = tuple(alias for alias in (capability.name, capability.title) if alias)
        descriptors.append(
            CapabilityDescriptor(
                name=name,
                description=capability.description or capability.title or "",
                kind=CapabilityKind.MCP,
                value=MCPCapability(
                    runtime, capability.capability_id, capability_type, tool_name
                ),
                provider="mcp-capability-router",
                metadata={
                    "aliases": aliases,
                    "mcp_type": capability_type,
                    "mcp_capability_id": capability.capability_id,
                    "mcp_server_id": capability.server_id,
                },
            )
        )
    return tuple(descriptors)
