"""Internal middleware applying Agloom capability routing inside agent graphs."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ToolCallRequest
from langchain.agents.middleware.types import ExtendedModelResponse, ModelResponse
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.errors import GraphBubbleUp
from langgraph.types import Command

from agloom._runtime import RunContext, ToolBudget, current_run
from agloom.errors import PolicyConfigurationError
from agloom.observability.events import EventName

if TYPE_CHECKING:
    from agloom.policy.manager import PolicyManager


class ToolRoutingMiddleware(AgentMiddleware):
    """Expose only routed tools, add dynamic MCP tools, and enforce run limits.

    For every model call, the model sees the tools selected by capability
    routing plus the MCP tools resolved for the current invocation;
    provider-native tools are withheld whenever the request offers no tools.
    For every tool call, cooperative cancellation and the loop tool-call budget
    are checked before the tool runs, and calls to agent tools that were not
    offered for the request are answered with an error instead of running.
    """

    @property
    def name(self) -> str:
        """The middleware name."""
        return "agloom_tool_routing"

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Any],
    ) -> Any:
        """Route the tools offered to the model."""
        run = current_run()
        if run is None:
            return handler(request)
        run.check_cancelled()
        return handler(request.override(tools=_routed_tools(request, run)))

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[Any]],
    ) -> Any:
        """Route the tools offered to the model."""
        run = current_run()
        if run is None:
            return await handler(request)
        run.check_cancelled()
        return await handler(request.override(tools=_routed_tools(request, run)))

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        """Resolve dynamic tools and enforce run limits before execution."""
        admitted = _admit_tool_call(request)
        if isinstance(admitted, ToolMessage):
            return admitted
        prepared, budget = admitted
        if budget is None:
            return handler(prepared)
        try:
            result = handler(prepared)
        except GraphBubbleUp:
            budget.release()
            raise
        except Exception:
            budget.settle()
            raise
        budget.settle()
        return result

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        """Resolve dynamic tools and enforce run limits before execution."""
        admitted = _admit_tool_call(request)
        if isinstance(admitted, ToolMessage):
            return admitted
        prepared, budget = admitted
        if budget is None:
            return await handler(prepared)
        try:
            result = await handler(prepared)
        except GraphBubbleUp:
            budget.release()
            raise
        except Exception:
            await budget.asettle()
            raise
        await budget.asettle()
        return result


def _routed_tools(
    request: ModelRequest, run: RunContext
) -> list[BaseTool | dict[str, Any]]:
    tools = [
        tool
        for tool in request.tools
        if (
            tool.name in run.tool_names
            if isinstance(tool, BaseTool)
            else run.tools_offered
        )
    ]
    present = {tool.name for tool in tools if isinstance(tool, BaseTool)}
    tools.extend(
        tool for name, tool in run.dynamic_tools.items() if name not in present
    )
    return tools


class ProviderToolGuard(AgentMiddleware):
    """The innermost model-call boundary of capability routing and governance.

    It routes the tools again after every other middleware ran, so tools that
    middleware adds are offered only when Agloom routed them. Provider-native
    tools (tool definitions given as dictionaries) run at the model provider,
    outside Agloom's tool-call path: they are offered only when the request
    offers tools; with a `PolicyManager`, only when the policy allows every
    call of them and they are not consequential, and otherwise the model call
    fails closed.

    A finite tool-call budget is incompatible with provider-native tools:
    the provider can execute multiple calls in a single request. Reject that
    combination before the model call, and only account for reported provider
    usage on runs that explicitly disable the tool-call limit.
    """

    def __init__(self, policy: PolicyManager | None = None) -> None:
        super().__init__()
        self._policy = policy

    @property
    def name(self) -> str:
        """The middleware name."""
        return "agloom_provider_tool_guard"

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Any],
    ) -> Any:
        """Offer only governed tools and account for provider-executed calls."""
        run = current_run()
        if run is None:
            return handler(request)
        response = handler(request.override(tools=self._governed(request, run)))
        if run.tool_budget is not None:
            run.tool_budget.record_executed(_provider_usage(response, run.tool_budget))
        return response

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[Any]],
    ) -> Any:
        """Offer only governed tools and account for provider-executed calls."""
        run = current_run()
        if run is None:
            return await handler(request)
        response = await handler(request.override(tools=self._governed(request, run)))
        if run.tool_budget is not None:
            await run.tool_budget.arecord_executed(
                _provider_usage(response, run.tool_budget)
            )
        return response

    def _governed(
        self, request: ModelRequest, run: RunContext
    ) -> list[BaseTool | dict[str, Any]]:
        if "tools" in request.model_settings:
            raise PolicyConfigurationError(
                "model_settings cannot bind tools outside Agloom's tool guard; "
                "declare them in ModelRequest.tools"
            )
        tools = _routed_tools(request, run)
        budget = run.tool_budget
        for tool in tools:
            if isinstance(tool, BaseTool):
                continue
            name = provider_tool_name(tool)
            label = name or "<unnamed>"
            if budget is not None and budget.limit is not None:
                raise PolicyConfigurationError(
                    f"provider-native tool {label!r} cannot enforce "
                    "LoopPolicy.max_tool_calls at the model provider; use a local "
                    "tool or explicitly disable the limit with "
                    "LoopPolicy(max_tool_calls=None)"
                )
            if self._policy is not None and (
                name is None or not self._policy._permits_unmediated(name)
            ):
                raise PolicyConfigurationError(
                    f"provider-native tool {label!r} runs at the model "
                    "provider, outside the policy's tool-call enforcement; "
                    "allow every call of it with an unconditional policy rule "
                    "and do not declare it consequential, or remove it"
                )
        return tools


def provider_tool_name(tool: Mapping[str, Any]) -> str | None:
    """Return the name a provider-native tool definition is called by."""
    function = tool.get("function")
    for candidate in (
        tool.get("name"),
        function.get("name") if isinstance(function, Mapping) else None,
        tool.get("type"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    return None


def _provider_usage(response: Any, budget: ToolBudget) -> int:
    """Count reported provider usage, rejecting unexpected hosted execution."""
    if isinstance(response, ExtendedModelResponse):
        response = response.model_response
    messages = response.result if isinstance(response, ModelResponse) else [response]
    count = sum(
        1
        for message in messages
        if isinstance(message, AIMessage)
        for block in message.content_blocks
        if block.get("type") == "server_tool_call"
    )
    if count and budget.limit is not None:
        raise PolicyConfigurationError(
            "the model reported provider-native tool calls despite a finite "
            "LoopPolicy.max_tool_calls; disable provider-side tool execution"
        )
    return count


def _admit_tool_call(
    request: ToolCallRequest,
) -> tuple[ToolCallRequest, ToolBudget | None] | ToolMessage:
    run = current_run(getattr(request.runtime, "config", None))
    if run is None:
        return request, None
    run.check_cancelled()
    name = request.tool_call["name"]
    if request.tool is not None and name not in run.tool_names:
        # The agent has the tool, but it was not offered for this request.
        run.emit(EventName.TOOL_CALL_DENIED, {"tool": name, "reason": "ToolNotOffered"})
        return ToolMessage(
            content=f"Tool {name!r} is not available for this request.",
            tool_call_id=request.tool_call.get("id") or "",
            name=name,
            status="error",
        )
    budget = run.tool_budget
    if budget is not None:
        budget.consume()
    dynamic = run.dynamic_tools.get(name)
    if dynamic is not None and request.tool is None:
        return request.override(tool=dynamic), budget
    return request, budget
