"""resourcera integration: admit model and tool calls by machine capacity."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from typing import Any, Self

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command
from pydantic import model_validator
from resourcera import (
    AdmissionRejectedError,
    AdmissionRequest,
    ResourceManager,
    WorkloadRequirements,
)

from agloom._asynchrony import async_only
from agloom.errors import ExecutionError
from agloom.integrations._config import IntegrationConfig, config_compat
from agloom.integrations._shared import sync_unsupported


class ResourceAdmissionConfig(IntegrationConfig):
    """Resource manager, workload requirements, and admission wait policy."""

    manager: ResourceManager
    model: WorkloadRequirements | None = None
    tools: WorkloadRequirements | None = None
    wait: bool = True
    wait_timeout: float | None = None

    @model_validator(mode="after")
    def _validate_admission(self) -> Self:
        if self.model is None and self.tools is None:
            raise ValueError(
                "ResourceAdmissionMiddleware needs model or tools requirements"
            )
        if self.wait and self.wait_timeout is not None and not self.wait_timeout > 0:
            raise ValueError("wait_timeout must be positive")
        return self


@async_only
class ResourceAdmissionMiddleware(AgentMiddleware):
    """Hold a resourcera capacity lease while model or tool calls run.

    Each governed call is admitted by an application-owned resourcera
    `ResourceManager` against its `WorkloadRequirements` and keeps the lease
    while it runs, so concurrent agents never overcommit the machine. With
    `wait`, a call waits for capacity (up to `wait_timeout` seconds); otherwise
    it is rejected at once. A rejected tool call is answered with an error the
    model can react to; a rejected model call raises `ExecutionError`.

    The manager is asynchronous: run the agent with `ainvoke`, `astream`, or
    `ainvoke_loop`.

    Args:
        config: The started manager and the requirements for model and/or tool calls.
    """

    @config_compat(ResourceAdmissionConfig, "manager", method=True)
    def __init__(self, config: ResourceAdmissionConfig) -> None:
        super().__init__()
        self._manager = config.manager
        self._model = self._request(config.model, config.wait, config.wait_timeout)
        self._tools = self._request(config.tools, config.wait, config.wait_timeout)

    @staticmethod
    def _request(
        requirements: WorkloadRequirements | None, wait: bool, timeout: float | None
    ) -> AdmissionRequest | None:
        if requirements is None:
            return None
        if wait and timeout is not None:
            return AdmissionRequest(
                requirements=requirements, wait=True, wait_timeout_seconds=timeout
            )
        return AdmissionRequest(requirements=requirements, wait=wait)

    @property
    def name(self) -> str:
        """The middleware name."""
        return "agloom_resource_admission"

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Any],
    ) -> Any:
        """Reject synchronous execution; admission is asynchronous."""
        if self._model is None:
            return handler(request)
        raise sync_unsupported("ResourceAdmissionMiddleware")

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[Any]],
    ) -> Any:
        """Run the model call while holding a capacity lease."""
        if self._model is None:
            return await handler(request)
        async with AsyncExitStack() as lease:
            try:
                await lease.enter_async_context(self._manager.admission(self._model))
            except AdmissionRejectedError as error:
                raise ExecutionError(
                    f"the model call was not admitted: {error.decision.reason}"
                ) from error
            return await handler(request)

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        """Reject synchronous execution; admission is asynchronous."""
        if self._tools is None:
            return handler(request)
        raise sync_unsupported("ResourceAdmissionMiddleware")

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        """Run the tool call while holding a capacity lease."""
        if self._tools is None:
            return await handler(request)
        async with AsyncExitStack() as lease:
            try:
                await lease.enter_async_context(self._manager.admission(self._tools))
            except AdmissionRejectedError as error:
                return _not_admitted(request, error)
            return await handler(request)


def _not_admitted(
    request: ToolCallRequest, error: AdmissionRejectedError
) -> ToolMessage:
    name = request.tool_call["name"]
    return ToolMessage(
        content=(
            f"Tool {name!r} was not run: not enough capacity "
            f"({error.decision.reason}). Try again later or continue "
            "without it."
        ),
        tool_call_id=request.tool_call.get("id") or "",
        name=name,
        status="error",
    )
