"""A bounded A2A 1.0 server adapter for policy-governed Agloom agents.

The adapter accepts text-only SDK ``Message`` inputs and returns SDK ``Task``,
artifact, and status events. Mount the returned official request handler with
``a2a.server.routes.create_jsonrpc_routes``. For local calls,
``invoke_in_process`` dispatches the same SDK request through that handler.

The A2A 1.4.0 ``ClientFactory`` provides transport-backed clients, not an
in-memory client transport; ``invoke_in_process`` is therefore a direct
server-handler call, not a local implementation of the SDK ``Client`` API.

Callers must be authenticated unless the executor is explicitly configured
with ``allow_anonymous=True``. Mount Starlette's ``AuthenticationMiddleware``
in front of the SDK routes so the SDK maps ``request.user`` into the
``ServerCallContext``; in-process callers pass an ``A2AUser`` themselves.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import warnings
from collections.abc import Awaitable, Callable, Sequence
from functools import wraps
from typing import ParamSpec, TypeVar, cast
from uuid import uuid4

from a2a.auth.user import User
from a2a.client import Client, ClientCallContext
from a2a.plugins import PluginManager
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.context import ServerCallContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler, RequestHandler
from a2a.server.tasks import (
    InMemoryTaskStore,
    PushNotificationConfigStore,
    PushNotificationSender,
)
from a2a.server.tasks.task_store import TaskStore
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    Artifact,
    ContentTypeNotSupportedError,
    InvalidAgentResponseError,
    InvalidParamsError,
    InvalidRequestError,
    Message,
    Part,
    Role,
    SendMessageRequest,
    StreamResponse,
    Task,
    TaskArtifactUpdateEvent,
    TaskState,
    TaskStatus,
    TaskStatusUpdateEvent,
)
from google.protobuf import json_format
from google.protobuf.timestamp_pb2 import Timestamp
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, SkipValidation, StrictBool

from agloom._asynchrony import async_only
from agloom.agent.agent import Agent
from agloom.errors import ConfigurationError
from agloom.policy.manager import PolicyManager

__all__ = [
    "A2AAgentCardConfig",
    "A2AAuthorizer",
    "A2AExecutorConfig",
    "A2AHandlerConfig",
    "A2AInvocationRequest",
    "A2ASendMessageToolConfig",
    "A2AUser",
    "AgloomAgentExecutor",
    "a2a_send_message_tool",
    "create_a2a_agent_card",
    "create_a2a_handler",
    "invoke_in_process",
]

_MAX_REMOTE_MESSAGE_CHARS = 32_000
_MAX_REMOTE_RESPONSE_CHARS = 64_000
_MAX_REMOTE_STREAM_EVENTS = 128
_MAX_REMOTE_ARTIFACTS = 16
_TEXT_MODES = ("text/plain",)
_TOOL_DESCRIPTION = "Send one text message to a remote A2A agent."

A2AAuthorizer = Callable[[ServerCallContext], bool | Awaitable[bool]]
"""Decides whether an authenticated A2A caller may use the agent."""


class _A2AInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)


class A2AExecutorConfig(_A2AInput):
    """Configure a policy-bound executor and its access and history rules.

    ``policy`` must be the same manager configured on ``agent``.
    ``authorize`` may be synchronous or asynchronous. ``allow_anonymous`` is
    only for trusted private deployments. ``require_history`` requires an
    agent backed by a checkpointer.
    """

    # Runtime collaborators are kept by identity; the executor checks the policy.
    agent: SkipValidation[Agent] = Field(exclude=True, repr=False)
    policy: SkipValidation[PolicyManager] = Field(exclude=True, repr=False)
    authorize: A2AAuthorizer | None = Field(default=None, exclude=True, repr=False)
    allow_anonymous: StrictBool = False
    require_history: StrictBool = False


class A2AHandlerConfig(A2AExecutorConfig):
    """Configure an executor and the SDK request handler that serves it.

    The handler uses an isolated in-memory store unless ``task_store`` is
    supplied. A card advertising push notifications requires both
    ``push_config_store`` and ``push_sender``.
    """

    agent_card: AgentCard
    task_store: TaskStore | None = Field(default=None, exclude=True, repr=False)
    push_config_store: PushNotificationConfigStore | None = Field(
        default=None, exclude=True, repr=False
    )
    push_sender: PushNotificationSender | None = Field(
        default=None, exclude=True, repr=False
    )
    plugins: PluginManager | None = Field(default=None, exclude=True, repr=False)


class A2AAgentCardConfig(_A2AInput):
    """Describe the SDK agent card, its text skills and supported operations.

    Supply the absolute JSON-RPC endpoint as ``url`` and at least one
    text-only ``AgentSkill`` in ``skills``.
    """

    name: str
    description: str
    url: str
    version: str
    skills: tuple[AgentSkill, ...]
    streaming: StrictBool = True
    push_notifications: StrictBool = False


class A2AInvocationRequest(_A2AInput):
    """Dispatch an SDK message request using an application-owned handler."""

    request_handler: SkipValidation[RequestHandler] = Field(exclude=True, repr=False)
    request: SendMessageRequest = Field(exclude=True, repr=False)
    context: ServerCallContext = Field(exclude=True, repr=False)


class A2ASendMessageToolConfig(_A2AInput):
    """Wrap an application-owned SDK client in a named LangChain tool."""

    client: SkipValidation[Client] = Field(exclude=True, repr=False)
    name: str = "a2a_send_message"
    description: str = _TOOL_DESCRIPTION
    client_context: ClientCallContext | None = Field(
        default=None, exclude=True, repr=False
    )


_P = ParamSpec("_P")
_R = TypeVar("_R")


def _legacy_a2a_input(
    model: type[_A2AInput], *positional: str, parameter: str = "config"
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Translate the old argument layout to the canonical single-object call."""
    required = {
        name for name, field in model.model_fields.items() if field.is_required()
    }

    def decorate(operation: Callable[_P, _R]) -> Callable[_P, _R]:
        method = operation.__name__ == "__init__"
        name = operation.__qualname__.removesuffix(".__init__")

        def resolve(
            args: tuple[object, ...], kwargs: dict[str, object]
        ) -> tuple[object, ...]:
            receiver, inputs = (args[:1], args[1:]) if method else ((), args)
            if parameter in kwargs or (inputs and isinstance(inputs[0], model)):
                if not kwargs and len(inputs) == 1:
                    return (*receiver, inputs[0])
                config = kwargs.get(parameter)
                if not inputs and len(kwargs) == 1 and isinstance(config, model):
                    return (*receiver, config)
                raise TypeError(f"{name} accepts one {model.__name__}")
            if len(inputs) > len(positional):
                raise TypeError(
                    f"{name} accepts at most {len(positional)} "
                    "legacy positional arguments"
                )
            values = dict(zip(positional, inputs, strict=False))
            if duplicate := values.keys() & kwargs.keys():
                raise TypeError(f"{name} got multiple values for {min(duplicate)!r}")
            values.update(kwargs)
            if unknown := values.keys() - model.model_fields.keys():
                raise TypeError(f"{name} got an unexpected keyword {min(unknown)!r}")
            if missing := required - values.keys():
                raise TypeError(
                    f"{name} is missing required arguments: "
                    f"{', '.join(sorted(missing))}"
                )
            warnings.warn(
                f"Passing arguments to {name} separately is deprecated; "
                f"pass one {model.__name__} instead.",
                DeprecationWarning,
                stacklevel=3,
            )
            return (*receiver, model(**values))

        call = cast(Callable[..., _R], operation)
        if inspect.iscoroutinefunction(operation):
            async_call = cast(Callable[..., Awaitable[object]], operation)

            @wraps(operation)
            async def async_compatible(*args: object, **kwargs: object) -> object:
                return await async_call(*resolve(args, kwargs))

            return cast(Callable[_P, _R], async_compatible)

        @wraps(operation)
        def compatible(*args: object, **kwargs: object) -> _R:
            return call(*resolve(args, kwargs))

        return cast(Callable[_P, _R], compatible)

    return decorate


class A2AUser(User):
    """An authenticated A2A caller identity for in-process requests.

    Remote requests get their identity from the SDK, which adapts the
    Starlette ``request.user`` set by authentication middleware.
    """

    def __init__(self, user_name: str) -> None:
        if not user_name:
            raise ConfigurationError("A2A user name must not be empty")
        self._user_name = user_name

    @property
    def is_authenticated(self) -> bool:
        """Always true: this object represents a verified caller."""
        return True

    @property
    def user_name(self) -> str:
        """The verified caller name."""
        return self._user_name


class _SendMessageArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=_MAX_REMOTE_MESSAGE_CHARS)
    context_id: str | None = Field(default=None, min_length=1, max_length=256)
    task_id: str | None = Field(default=None, min_length=1, max_length=256)


class AgloomAgentExecutor(AgentExecutor):
    """Run one text A2A user message through a policy-bound Agloom ``Agent``.

    The same ``PolicyManager`` instance must be configured on the agent and
    supplied here. Unsupported A2A parts and roles are rejected rather than
    silently converted; exceptions and task cancellation are left to the SDK
    lifecycle to propagate and record.

    Every request and cancellation is checked before any work happens: the
    caller must be authenticated (unless ``allow_anonymous``) and, when an
    ``authorize`` callback is given, it must return ``True``.

    Conversation history across messages exists only when the agent has a
    checkpointer. Each caller's conversation is then stored under its own
    LangGraph thread, derived from the tenant, user name, and A2A context ID,
    so callers cannot read or extend another caller's history by reusing a
    context ID. The agent's checkpoint authorizer must accept these
    ``a2a:``-prefixed thread IDs. Without a checkpointer every message is
    answered statelessly; pass ``require_history=True`` to reject that setup.

    Raises:
        ConfigurationError: If ``policy`` is not the agent's policy manager,
            or history is required and the agent has no checkpointer.
    """

    @_legacy_a2a_input(A2AExecutorConfig, "agent", "policy")
    def __init__(self, config: A2AExecutorConfig) -> None:
        if not isinstance(config.policy, PolicyManager):
            raise ConfigurationError("policy must be an Agloom PolicyManager")
        if config.agent.policy is not config.policy:
            raise ConfigurationError(
                "agent must be created with the supplied PolicyManager"
            )
        if config.require_history and not config.agent.persistent:
            raise ConfigurationError(
                "require_history needs an agent configured with a checkpointer"
            )
        self._agent = config.agent
        self._authorize_caller = config.authorize
        self._allow_anonymous = config.allow_anonymous

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        """Invoke the agent and publish the SDK task lifecycle events."""
        await self._authorize(context.call_context)
        message = context.message
        if message is None:
            raise InvalidParamsError(message="A2A request has no message")
        if message.role != Role.ROLE_USER:
            raise InvalidParamsError(message="A2A input message must have user role")
        text = _text_input(message)
        task_id = context.task_id
        context_id = context.context_id
        if not task_id or not context_id:
            raise InvalidParamsError(message="A2A task and context IDs are required")

        await event_queue.enqueue_event(
            Task(
                id=task_id,
                context_id=context_id,
                status=_status(TaskState.TASK_STATE_WORKING),
                history=[message],
            )
        )

        config: RunnableConfig = {}
        if self._agent.persistent:
            config["configurable"] = {
                "thread_id": _thread_id(context.call_context, context_id)
            }
        result = await self._agent.ainvoke(text, config=config)
        response_text = _response_text(result)
        artifact = Artifact(
            artifact_id=uuid4().hex,
            name="response",
            parts=[Part(text=response_text)],
        )
        await event_queue.enqueue_event(
            TaskArtifactUpdateEvent(
                task_id=task_id,
                context_id=context_id,
                artifact=artifact,
                append=False,
                last_chunk=True,
            )
        )
        response_message = Message(
            message_id=uuid4().hex,
            context_id=context_id,
            task_id=task_id,
            role=Role.ROLE_AGENT,
            parts=[Part(text=response_text)],
        )
        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=task_id,
                context_id=context_id,
                status=_status(
                    TaskState.TASK_STATE_COMPLETED,
                    message=response_message,
                ),
            )
        )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        """Publish the SDK cancellation state before the SDK cancels execution."""
        await self._authorize(context.call_context)
        task_id = context.task_id
        context_id = context.context_id
        if not task_id or not context_id:
            raise InvalidParamsError(message="A2A task and context IDs are required")
        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=task_id,
                context_id=context_id,
                status=_status(TaskState.TASK_STATE_CANCELED),
            )
        )

    async def _authorize(self, call_context: ServerCallContext) -> None:
        if not call_context.user.is_authenticated and not self._allow_anonymous:
            raise InvalidRequestError(message="A2A caller must be authenticated")
        if self._authorize_caller is None:
            return
        allowed = self._authorize_caller(call_context)
        if inspect.isawaitable(allowed):
            allowed = await allowed
        if allowed is not True:
            raise InvalidRequestError(message="A2A caller is not authorized")


@_legacy_a2a_input(A2AAgentCardConfig)
def create_a2a_agent_card(config: A2AAgentCardConfig) -> AgentCard:
    """Build an SDK ``AgentCard`` matching what ``AgloomAgentExecutor`` serves.

    The card advertises the JSON-RPC binding of A2A 1.0 at ``url`` and
    ``text/plain`` input and output modes, which is the only content the
    executor accepts and returns. Skills default to these modes when they
    declare none and may not declare any other.

    Raises:
        ConfigurationError: If a required field is empty, no skill is given,
            or a skill declares a mode other than ``text/plain``.
    """
    if not all((config.name, config.description, config.url, config.version)):
        raise ConfigurationError("A2A agent card fields must not be empty")
    if not config.skills:
        raise ConfigurationError("A2A agent cards require at least one skill")
    card_skills = []
    for skill in config.skills:
        unsupported = sorted(
            {*skill.input_modes, *skill.output_modes}.difference(_TEXT_MODES)
        )
        if unsupported:
            raise ConfigurationError(
                f"A2A skill {skill.id!r} declares unsupported modes "
                f"{unsupported}; the Agloom executor handles only text/plain"
            )
        copied = AgentSkill()
        copied.CopyFrom(skill)
        if not copied.input_modes:
            copied.input_modes.extend(_TEXT_MODES)
        if not copied.output_modes:
            copied.output_modes.extend(_TEXT_MODES)
        card_skills.append(copied)
    return AgentCard(
        name=config.name,
        description=config.description,
        version=config.version,
        supported_interfaces=[
            AgentInterface(
                url=config.url, protocol_binding="JSONRPC", protocol_version="1.0"
            )
        ],
        capabilities=AgentCapabilities(
            streaming=config.streaming, push_notifications=config.push_notifications
        ),
        default_input_modes=list(_TEXT_MODES),
        default_output_modes=list(_TEXT_MODES),
        skills=card_skills,
    )


@_legacy_a2a_input(A2AHandlerConfig, "agent", "policy", "agent_card")
def create_a2a_handler(config: A2AHandlerConfig) -> DefaultRequestHandler:
    """Create the official SDK request handler for an Agloom agent.

    Mount it with the A2A SDK, for example:

    ``create_jsonrpc_routes(handler, "/a2a")``

    The default in-memory task store scopes tasks to the tenant and user name
    in the call context. A supplied task store owns its isolation policy.
    Push notifications, plugins (for example the SDK's
    ``a2a.plugins.otel.OpenTelemetryPlugin`` for W3C trace propagation), and
    task persistence are delegated to the SDK unchanged.

    Raises:
        ConfigurationError: If the card advertises push notifications without
            both a push config store and a push sender.
    """
    if config.agent_card.capabilities.push_notifications and (
        config.push_config_store is None or config.push_sender is None
    ):
        raise ConfigurationError(
            "push notifications need both push_config_store and push_sender"
        )
    return DefaultRequestHandler(
        agent_executor=AgloomAgentExecutor(config),
        task_store=(
            config.task_store
            if config.task_store is not None
            else InMemoryTaskStore(owner_resolver=_scope_id)
        ),
        agent_card=config.agent_card,
        push_config_store=config.push_config_store,
        push_sender=config.push_sender,
        plugins=config.plugins,
    )


@_legacy_a2a_input(
    A2AInvocationRequest,
    "request_handler",
    "request",
    "context",
    parameter="invocation",
)
async def invoke_in_process(invocation: A2AInvocationRequest) -> Message | Task:
    """Dispatch an SDK request through the SDK handler without a wire transport.

    This calls the official handler's ``on_message_send`` method directly;
    request validation, task storage, executor events, and returned SDK models
    are the same as the server path.
    """
    return await invocation.request_handler.on_message_send(
        invocation.request, invocation.context
    )


@_legacy_a2a_input(A2ASendMessageToolConfig, "client")
def a2a_send_message_tool(config: A2ASendMessageToolConfig) -> StructuredTool:
    """Create an async LangChain tool around an application-owned A2A client.

    The tool sends one SDK ``SendMessageRequest`` containing a text
    ``Message`` and returns the SDK ``Message`` or aggregated ``Task`` as
    protocol JSON. Input is limited to 32,000 characters; responses are limited
    to 128 stream events, 16 artifacts, and 64,000 serialized characters. It
    never creates or closes ``client``. Applications may create it with
    ``await a2a.client.create_client(card_or_url)`` and close it when their own
    lifecycle ends.

    Add the returned tool to ``AgentConfig(tools=..., policy=...)`` so
    Agloom's ``PolicyManager`` governs this remote action like other tools.
    Use asynchronous agent methods because the SDK client is asynchronous.
    """

    async def send_message(
        text: str,
        context_id: str | None = None,
        task_id: str | None = None,
    ) -> str:
        message = Message(
            message_id=uuid4().hex,
            role=Role.ROLE_USER,
            parts=[Part(text=text)],
        )
        if context_id is not None:
            message.context_id = context_id
        if task_id is not None:
            message.task_id = task_id
        request = SendMessageRequest(message=message)
        return await _send_remote_request(config.client, request, config.client_context)

    @async_only
    def send_message_sync(
        text: str,
        context_id: str | None = None,
        task_id: str | None = None,
    ) -> str:
        raise ConfigurationError(
            "A2A SDK clients are asynchronous; use ainvoke or astream"
        )

    return StructuredTool.from_function(
        func=send_message_sync,
        coroutine=send_message,
        name=config.name,
        description=config.description,
        args_schema=_SendMessageArguments,
    )


async def _send_remote_request(
    client: Client,
    request: SendMessageRequest,
    client_context: ClientCallContext | None,
) -> str:
    task: Task | None = None
    artifacts: dict[str, Artifact] = {}
    message: Message | None = None
    event_count = 0

    async for response in client.send_message(request, context=client_context):
        if not isinstance(response, StreamResponse):
            raise InvalidAgentResponseError(
                message="A2A client yielded a non-SDK StreamResponse"
            )
        event_count += 1
        if event_count > _MAX_REMOTE_STREAM_EVENTS:
            raise InvalidAgentResponseError(
                message="A2A response exceeded the stream event limit"
            )
        _check_response_size(json_format.MessageToJson(response))
        payload = response.WhichOneof("payload")
        if payload == "message":
            if task is not None or message is not None:
                raise InvalidAgentResponseError(
                    message="A2A response mixed or repeated message and task results"
                )
            message = Message()
            message.CopyFrom(response.message)
        elif payload == "task":
            if message is not None:
                raise InvalidAgentResponseError(
                    message="A2A response mixed message and task results"
                )
            incoming_task = response.task
            task = _ensure_task(task, incoming_task.id, incoming_task.context_id)
            task.CopyFrom(incoming_task)
            for artifact in incoming_task.artifacts:
                _store_artifact(artifacts, artifact)
        elif payload == "status_update":
            if message is not None:
                raise InvalidAgentResponseError(
                    message="A2A response mixed message and task results"
                )
            update = response.status_update
            task = _ensure_task(task, update.task_id, update.context_id)
            task.status.CopyFrom(update.status)
        elif payload == "artifact_update":
            if message is not None:
                raise InvalidAgentResponseError(
                    message="A2A response mixed message and task results"
                )
            update = response.artifact_update
            task = _ensure_task(task, update.task_id, update.context_id)
            _store_artifact(artifacts, update.artifact, append=update.append)
        else:
            raise InvalidAgentResponseError(
                message="A2A client yielded a StreamResponse without a payload"
            )

    if message is not None:
        return _protocol_json(message)
    if task is None:
        raise InvalidAgentResponseError(
            message="A2A client stream ended without a message or task"
        )

    task.artifacts.clear()
    for artifact in artifacts.values():
        task.artifacts.add().CopyFrom(artifact)
    return _protocol_json(task)


def _ensure_task(task: Task | None, task_id: str, context_id: str) -> Task:
    if not task_id or not context_id:
        raise InvalidAgentResponseError(
            message="A2A task response requires task and context IDs"
        )
    if task is None:
        return Task(id=task_id, context_id=context_id)
    if task.id and task.id != task_id:
        raise InvalidAgentResponseError(message="A2A task ID changed in the stream")
    if task.context_id and task.context_id != context_id:
        raise InvalidAgentResponseError(message="A2A context ID changed in the stream")
    return task


def _store_artifact(
    artifacts: dict[str, Artifact],
    artifact: Artifact,
    *,
    append: bool = False,
) -> None:
    if not artifact.artifact_id:
        raise InvalidAgentResponseError(
            message="A2A artifact response requires an artifact ID"
        )
    current = artifacts.get(artifact.artifact_id)
    if not append or current is None:
        if current is None and len(artifacts) >= _MAX_REMOTE_ARTIFACTS:
            raise InvalidAgentResponseError(
                message="A2A response exceeded the artifact limit"
            )
        saved = Artifact()
        saved.CopyFrom(artifact)
        artifacts[artifact.artifact_id] = saved
        return
    current.parts.extend(artifact.parts)
    if artifact.name:
        current.name = artifact.name
    if artifact.description:
        current.description = artifact.description
    if artifact.metadata.fields:
        current.metadata.CopyFrom(artifact.metadata)
    if artifact.extensions:
        current.extensions.extend(artifact.extensions)


def _protocol_json(message: Message | Task) -> str:
    result = json_format.MessageToJson(message)
    _check_response_size(result)
    return result


def _check_response_size(value: str) -> None:
    if len(value) > _MAX_REMOTE_RESPONSE_CHARS:
        raise InvalidAgentResponseError(
            message="A2A response exceeded the output size limit"
        )


def _text_input(message: Message) -> str:
    parts: Sequence[Part] = message.parts
    if not parts:
        raise InvalidParamsError(message="A2A input requires at least one text part")
    text: list[str] = []
    for part in parts:
        if part.WhichOneof("content") != "text":
            raise ContentTypeNotSupportedError(
                message="Agloom A2A input currently supports text parts only"
            )
        text.append(part.text)
    value = "\n".join(text)
    if not value:
        raise InvalidParamsError(message="A2A input text must not be empty")
    if len(value) > _MAX_REMOTE_MESSAGE_CHARS:
        raise InvalidParamsError(message="A2A input text exceeds the size limit")
    return value


def _response_text(response: object) -> str:
    if not isinstance(response, AIMessage):
        raise InvalidAgentResponseError(
            message="Agloom A2A execution must return a LangChain AIMessage"
        )
    content = response.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        blocks: list[str] = []
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "text":
                raise InvalidAgentResponseError(
                    message="Agloom A2A output currently supports text content only"
                )
            text = block.get("text")
            if not isinstance(text, str):
                raise InvalidAgentResponseError(
                    message="A2A text output blocks must contain string text"
                )
            blocks.append(text)
        return "\n".join(blocks)
    raise InvalidAgentResponseError(
        message="Agloom A2A output currently supports text content only"
    )


def _thread_id(call_context: ServerCallContext, context_id: str) -> str:
    return _scope_id(call_context, context_id)


def _scope_id(call_context: ServerCallContext, *parts: str) -> str:
    scope = json.dumps(
        [call_context.tenant, call_context.user.user_name, *parts],
        separators=(",", ":"),
    )
    return "a2a:" + hashlib.sha256(scope.encode()).hexdigest()


def _status(
    state: TaskState,
    *,
    message: Message | None = None,
) -> TaskStatus:
    timestamp = Timestamp()
    timestamp.GetCurrentTime()
    return TaskStatus(state=state, message=message, timestamp=timestamp)
