"""Offline tests for the SDK-native A2A executor and handler."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, get_type_hints

import httpx
import pytest
from a2a.client import Client, ClientCallContext, ClientConfig, create_client
from a2a.server.agent_execution import RequestContext
from a2a.server.context import ServerCallContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import (
    AgentCard,
    AgentInterface,
    AgentSkill,
    Artifact,
    ContentTypeNotSupportedError,
    GetTaskRequest,
    InvalidAgentResponseError,
    InvalidRequestError,
    ListTasksRequest,
    Message,
    Part,
    Role,
    SendMessageRequest,
    StreamResponse,
    Task,
    TaskArtifactUpdateEvent,
    TaskNotFoundError,
    TaskState,
    TaskStatus,
    TaskStatusUpdateEvent,
)
from agentbarrier.runtime import (
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)
from google.protobuf.struct_pb2 import Struct, Value
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.authentication import (
    AuthCredentials,
    AuthenticationBackend,
    SimpleUser,
)
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import HTTPConnection

from agloom import (
    AgentConfig,
    CheckpointConfig,
    ObservabilityConfig,
    TopologyConfig,
    create_agent,
)
from agloom._asynchrony import runs_only_asynchronously
from agloom.a2a import (
    A2AAgentCardConfig,
    A2AExecutorConfig,
    A2AHandlerConfig,
    A2AInvocationRequest,
    A2ASendMessageToolConfig,
    A2AUser,
    AgloomAgentExecutor,
    _thread_id,
    a2a_send_message_tool,
    create_a2a_agent_card,
    create_a2a_handler,
    invoke_in_process,
)
from agloom.errors import ConfigurationError
from agloom.policy.manager import PolicyManager
from helpers import ScriptedChatModel, tool_call

# Keep exercising the established behavior through legacy callers while checking
# their warnings explicitly in the compatibility test below.
pytestmark = pytest.mark.filterwarnings(
    "ignore:^Passing arguments to .* separately is deprecated:DeprecationWarning"
)
_require_canonical_inputs = pytest.mark.filterwarnings(
    "error:^Passing arguments to .* separately is deprecated:DeprecationWarning"
)


def test_a2a_adapters_are_public_exports() -> None:
    import agloom
    from agloom import (
        AgloomAgentExecutor as PublicExecutor,
    )
    from agloom import (
        a2a_send_message_tool as public_send_message_tool,
    )
    from agloom import (
        create_a2a_handler as public_create_handler,
    )
    from agloom import (
        invoke_in_process as public_invoke_in_process,
    )

    assert PublicExecutor is AgloomAgentExecutor
    assert public_send_message_tool is a2a_send_message_tool
    assert public_create_handler is create_a2a_handler
    assert public_invoke_in_process is invoke_in_process
    for model in (
        A2AAgentCardConfig,
        A2AExecutorConfig,
        A2AHandlerConfig,
        A2AInvocationRequest,
        A2ASendMessageToolConfig,
    ):
        assert getattr(agloom, model.__name__) is model


@pytest.mark.parametrize(
    ("operation", "parameter", "model"),
    [
        (AgloomAgentExecutor, "config", A2AExecutorConfig),
        (create_a2a_agent_card, "config", A2AAgentCardConfig),
        (create_a2a_handler, "config", A2AHandlerConfig),
        (invoke_in_process, "invocation", A2AInvocationRequest),
        (a2a_send_message_tool, "config", A2ASendMessageToolConfig),
    ],
)
def test_a2a_public_signatures(operation, parameter, model) -> None:
    subject = operation.__init__ if operation is AgloomAgentExecutor else operation
    assert tuple(inspect.signature(operation).parameters) == (parameter,)
    assert get_type_hints(subject)[parameter] is model


def test_a2a_sdk_callback_signatures_are_unchanged() -> None:
    for callback in (AgloomAgentExecutor.execute, AgloomAgentExecutor.cancel):
        assert tuple(inspect.signature(callback).parameters) == (
            "self",
            "context",
            "event_queue",
        )
        assert inspect.iscoroutinefunction(callback)
    assert inspect.iscoroutinefunction(invoke_in_process)


class _CaptureQueue(EventQueue):
    def __init__(self) -> None:
        self.events: list[object] = []

    async def enqueue_event(self, event: object) -> None:
        self.events.append(event)


class _MockA2AClient:
    def __init__(
        self,
        responses: list[StreamResponse] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.responses = responses or []
        self.error = error
        self.requests: list[tuple[SendMessageRequest, ClientCallContext | None]] = []

    async def send_message(
        self,
        request: SendMessageRequest,
        *,
        context: ClientCallContext | None = None,
    ) -> AsyncIterator[StreamResponse]:
        self.requests.append((request, context))
        if self.error is not None:
            raise self.error
        for response in self.responses:
            yield response


class _Agent:
    def __init__(
        self,
        policy: PolicyManager,
        response: AIMessage | None = None,
        operation: Callable[[str, dict[str, Any]], Awaitable[AIMessage]] | None = None,
        *,
        persistent: bool = True,
    ) -> None:
        self.policy = policy
        self.persistent = persistent
        self.response = response or AIMessage(content="A2A answer")
        self.operation = operation
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def ainvoke(self, text: str, *, config: dict[str, Any]) -> AIMessage:
        self.calls.append((text, config))
        if self.operation is not None:
            return await self.operation(text, config)
        return self.response


@pytest.fixture
def policy(barrier_store: SQLiteRuntimeStore) -> PolicyManager:
    return PolicyManager(
        policy=RuntimePolicy(version="a2a-test", rules=()),
        store=barrier_store,
        namespace="a2a-tests",
    )


def _context(
    message: Message | None = None,
    *,
    task_id: str = "task-1",
    context_id: str = "context-1",
    call_context: ServerCallContext | None = None,
) -> RequestContext:
    request = SendMessageRequest(message=message) if message is not None else None
    return RequestContext(
        call_context=call_context if call_context is not None else _caller(),
        request=request,
        task_id=task_id,
        context_id=context_id,
    )


def _caller(name: str = "alice", tenant: str = "") -> ServerCallContext:
    return ServerCallContext(user=A2AUser(name), tenant=tenant)


def _user_message(*parts: Part) -> Message:
    return Message(
        message_id="message-1",
        role=Role.ROLE_USER,
        parts=list(parts),
    )


def _card() -> AgentCard:
    return AgentCard(
        name="Agloom test agent",
        description="Offline test agent",
        version="1",
        supported_interfaces=[
            AgentInterface(
                url="http://localhost/a2a",
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            )
        ],
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
    )


def test_a2a_input_models_validate_fields(policy: PolicyManager) -> None:
    cases = [
        (
            A2AExecutorConfig,
            {"agent": _Agent(policy), "policy": policy, "allow_anonymous": "true"},
            "allow_anonymous",
        ),
        (
            A2AAgentCardConfig,
            {
                "name": "a",
                "description": "d",
                "url": "u",
                "version": "1",
                "skills": ["bad"],
            },
            "skills",
        ),
        (
            A2AHandlerConfig,
            {"agent": _Agent(policy), "policy": policy, "agent_card": "bad"},
            "agent_card",
        ),
        (
            A2AInvocationRequest,
            {"request_handler": object(), "request": "bad", "context": _caller()},
            "request",
        ),
        (
            A2ASendMessageToolConfig,
            {"client": _MockA2AClient(), "client_context": "bad"},
            "client_context",
        ),
    ]
    for model, values, field in cases:
        with pytest.raises(ValidationError, match=field):
            model(**values)


@_require_canonical_inputs
async def test_a2a_legacy_calls_warn_and_delegate(policy: PolicyManager) -> None:
    agent = _Agent(policy)
    skill = AgentSkill(id="review", name="Review", description="Review text.")

    with pytest.warns(DeprecationWarning, match="A2AAgentCardConfig"):
        card = create_a2a_agent_card(
            name="Reviewer",
            description="Review text",
            url="http://a/a2a",
            version="1",
            skills=[skill],
        )
    assert card == create_a2a_agent_card(
        A2AAgentCardConfig(
            name=card.name,
            description=card.description,
            url=card.supported_interfaces[0].url,
            version=card.version,
            skills=(skill,),
        )
    )
    with pytest.warns(DeprecationWarning, match="A2AExecutorConfig"):
        executor = AgloomAgentExecutor(agent=agent, policy=policy)
    assert isinstance(executor, AgloomAgentExecutor)
    with pytest.warns(DeprecationWarning, match="A2AHandlerConfig") as warnings:
        handler = create_a2a_handler(agent, policy=policy, agent_card=card)
    assert len(warnings) == 1
    assert warnings[0].filename == __file__
    request = SendMessageRequest(message=_user_message(Part(text="legacy")))
    try:
        with pytest.warns(DeprecationWarning, match="A2AInvocationRequest"):
            result = await invoke_in_process(
                request_handler=handler, request=request, context=_caller()
            )
        assert isinstance(result, Task)
        assert result.artifacts[0].parts[0].text == "A2A answer"
    finally:
        await handler.aclose()
    with pytest.warns(DeprecationWarning, match="A2ASendMessageToolConfig"):
        tool = a2a_send_message_tool(_MockA2AClient(), name="legacy_remote")
    assert tool.name == "legacy_remote"
    with pytest.raises(TypeError, match="accepts one A2ASendMessageToolConfig"):
        a2a_send_message_tool(
            A2ASendMessageToolConfig(client=_MockA2AClient()), name="mixed"
        )


def test_a2a_legacy_argument_errors_are_explicit(policy: PolicyManager) -> None:
    agent = _Agent(policy)
    card = _card()
    with pytest.raises(TypeError, match="at most 3 legacy positional arguments"):
        create_a2a_handler(agent, policy, card, object())
    with pytest.raises(TypeError, match="multiple values for 'policy'"):
        create_a2a_handler(agent, policy, policy=policy, agent_card=card)
    with pytest.raises(TypeError, match="unexpected keyword 'unknown'"):
        create_a2a_handler(agent, policy, card, unknown=True)
    with pytest.raises(TypeError, match="missing required arguments: agent_card"):
        create_a2a_handler(agent, policy)


@_require_canonical_inputs
async def test_executor_maps_sdk_message_to_task_artifact_and_status(
    policy: PolicyManager,
) -> None:
    agent = _Agent(policy)
    executor = AgloomAgentExecutor(
        A2AExecutorConfig(agent=agent, policy=policy)  # type: ignore[arg-type]
    )
    queue = _CaptureQueue()
    incoming = _user_message(Part(text="first"), Part(text="second"))

    await executor.execute(_context(incoming), queue)

    assert agent.calls == [
        (
            "first\nsecond",
            {"configurable": {"thread_id": _thread_id(_caller(), "context-1")}},
        )
    ]
    initial, artifact_event, completed = queue.events
    assert isinstance(initial, Task)
    assert initial.id == "task-1"
    assert initial.context_id == "context-1"
    assert initial.status.state == TaskState.TASK_STATE_WORKING
    assert initial.history[0].task_id == "task-1"
    assert initial.history[0].context_id == "context-1"
    assert [part.text for part in initial.history[0].parts] == ["first", "second"]
    assert isinstance(artifact_event, TaskArtifactUpdateEvent)
    assert artifact_event.artifact.name == "response"
    assert artifact_event.artifact.parts[0].text == "A2A answer"
    assert artifact_event.last_chunk
    assert isinstance(completed, TaskStatusUpdateEvent)
    assert completed.status.state == TaskState.TASK_STATE_COMPLETED
    assert completed.status.message.role == Role.ROLE_AGENT
    assert completed.status.message.parts[0].text == "A2A answer"


async def test_real_agloom_agent_keeps_a2a_tool_actions_under_policy(
    barrier_store: SQLiteRuntimeStore,
) -> None:
    executed: list[str] = []

    @tool
    def protected_action(value: str) -> str:
        """Record a protected action."""
        executed.append(value)
        return "executed"

    policy = PolicyManager(
        policy=RuntimePolicy(
            version="a2a-deny",
            rules=(
                PolicyRule("deny action", PolicyEffect.DENY, tool="protected_action"),
            ),
        ),
        store=barrier_store,
        namespace="a2a-tests",
        on_denied="inform_model",
    )

    def respond(call: Any) -> AIMessage | str:
        if call.last.type == "tool":
            return "the action was denied"
        return tool_call("protected_action", {"value": "must-not-run"})

    agent = create_agent(
        AgentConfig(
            model=ScriptedChatModel(responder=respond),
            tools=[protected_action],
            topology=TopologyConfig(pattern="react"),
            policy=policy,
        )
    )
    executor = AgloomAgentExecutor(agent, policy)
    queue = _CaptureQueue()

    await executor.execute(
        _context(_user_message(Part(text="run the protected action"))),
        queue,
    )

    assert executed == []
    assert isinstance(queue.events[-1], TaskStatusUpdateEvent)
    assert queue.events[-1].status.message.parts[0].text == "the action was denied"


async def test_remote_client_tool_can_be_added_and_governed_by_policy(
    barrier_store: SQLiteRuntimeStore,
) -> None:
    client = _MockA2AClient()
    remote_tool = a2a_send_message_tool(client)  # type: ignore[arg-type]
    policy = PolicyManager(
        policy=RuntimePolicy(
            version="a2a-tool-deny",
            rules=(
                PolicyRule(
                    "deny remote send",
                    PolicyEffect.DENY,
                    tool="a2a_send_message",
                ),
            ),
        ),
        store=barrier_store,
        namespace="a2a-tests",
        on_denied="inform_model",
    )

    def respond(call: Any) -> AIMessage | str:
        if call.last.type == "tool":
            return "remote request denied"
        return tool_call("a2a_send_message", {"text": "must-not-send"})

    agent = create_agent(
        AgentConfig(
            model=ScriptedChatModel(responder=respond),
            tools=[remote_tool],
            topology=TopologyConfig(pattern="react"),
            policy=policy,
        )
    )

    result = await agent.ainvoke("send a remote request")

    assert client.requests == []
    assert "remote request denied" in result.text


async def test_executor_requires_same_policy_manager(
    policy: PolicyManager,
    barrier_store: SQLiteRuntimeStore,
) -> None:
    different_policy = PolicyManager(
        policy=RuntimePolicy(version="different", rules=()),
        store=barrier_store,
    )

    with pytest.raises(ConfigurationError, match="supplied PolicyManager"):
        AgloomAgentExecutor(_Agent(different_policy), policy)  # type: ignore[arg-type]


async def test_executor_rejects_invalid_policy_type_and_message_role(
    policy: PolicyManager,
) -> None:
    with pytest.raises(ConfigurationError, match="PolicyManager"):
        AgloomAgentExecutor(_Agent(policy), None)  # type: ignore[arg-type]

    executor = AgloomAgentExecutor(_Agent(policy), policy)  # type: ignore[arg-type]
    with pytest.raises(Exception, match="must have user role"):
        await executor.execute(
            _context(
                Message(
                    role=Role.ROLE_AGENT,
                    parts=[Part(text="not a user message")],
                )
            ),
            _CaptureQueue(),
        )


async def test_executor_uses_sdk_generated_ids_and_cancel_requires_task_id(
    policy: PolicyManager,
) -> None:
    from a2a.types import InvalidParamsError

    agent = _Agent(policy)
    executor = AgloomAgentExecutor(agent, policy)  # type: ignore[arg-type]
    request = _context(_user_message(Part(text="hello")), task_id="", context_id="")
    assert request.task_id
    assert request.context_id
    await executor.execute(request, _CaptureQueue())
    assert agent.calls[0][1]["configurable"]["thread_id"] == _thread_id(
        _caller(), request.context_id
    )

    with pytest.raises(InvalidParamsError, match="task and context IDs"):
        await executor.cancel(_context(task_id=""), _CaptureQueue())


async def test_executor_rejects_requests_without_task_ids(
    policy: PolicyManager,
) -> None:
    from a2a.types import InvalidParamsError

    class _NoIds(RequestContext):
        @property
        def task_id(self) -> str | None:
            return None

    request = _context(_user_message(Part(text="hello")))
    request.__class__ = _NoIds
    agent = _Agent(policy)
    executor = AgloomAgentExecutor(agent, policy)  # type: ignore[arg-type]

    with pytest.raises(InvalidParamsError, match="task and context IDs"):
        await executor.execute(request, _CaptureQueue())
    assert agent.calls == []


async def test_executor_rejects_non_text_sdk_parts(policy: PolicyManager) -> None:
    executor = AgloomAgentExecutor(_Agent(policy), policy)  # type: ignore[arg-type]
    queue = _CaptureQueue()
    incoming = _user_message(Part(data=Value(string_value="structured")))

    with pytest.raises(ContentTypeNotSupportedError):
        await executor.execute(_context(incoming), queue)

    assert queue.events == []


async def test_executor_rejects_oversized_text(policy: PolicyManager) -> None:
    from a2a.types import InvalidParamsError

    agent = _Agent(policy)
    executor = AgloomAgentExecutor(agent, policy)  # type: ignore[arg-type]
    queue = _CaptureQueue()
    incoming = _user_message(Part(text="x" * 32_001))

    with pytest.raises(InvalidParamsError, match="size limit"):
        await executor.execute(_context(incoming), queue)

    assert agent.calls == []
    assert queue.events == []


async def test_executor_propagates_agent_errors(policy: PolicyManager) -> None:
    async def fail(_: str, __: dict[str, Any]) -> AIMessage:
        raise RuntimeError("model failed")

    executor = AgloomAgentExecutor(
        _Agent(policy, operation=fail),
        policy,
    )  # type: ignore[arg-type]
    queue = _CaptureQueue()

    with pytest.raises(RuntimeError, match="model failed"):
        await executor.execute(_context(_user_message(Part(text="hello"))), queue)

    assert len(queue.events) == 1
    assert isinstance(queue.events[0], Task)


async def test_executor_propagates_cancellation_and_publishes_canceled_state(
    policy: PolicyManager,
) -> None:
    started = asyncio.Event()

    async def wait_forever(_: str, __: dict[str, Any]) -> AIMessage:
        started.set()
        await asyncio.Future()
        return AIMessage(content="unreachable")

    executor = AgloomAgentExecutor(
        _Agent(policy, operation=wait_forever),
        policy,
    )  # type: ignore[arg-type]
    queue = _CaptureQueue()
    execution = asyncio.create_task(
        executor.execute(_context(_user_message(Part(text="hello"))), queue)
    )
    await started.wait()
    execution.cancel()

    with pytest.raises(asyncio.CancelledError):
        await execution

    await executor.cancel(_context(), queue)
    assert isinstance(queue.events[-1], TaskStatusUpdateEvent)
    assert queue.events[-1].status.state == TaskState.TASK_STATE_CANCELED


@_require_canonical_inputs
async def test_official_handler_and_in_process_path_use_sdk_request_semantics(
    policy: PolicyManager,
) -> None:
    agent = _Agent(policy)
    handler = create_a2a_handler(
        config=A2AHandlerConfig(agent=agent, policy=policy, agent_card=_card())  # type: ignore[arg-type]
    )
    request = SendMessageRequest(
        message=_user_message(Part(text="request through SDK handler"))
    )

    try:
        result = await invoke_in_process(
            A2AInvocationRequest(
                request_handler=handler, request=request, context=_caller()
            )
        )
    finally:
        await handler.aclose()

    assert isinstance(handler, DefaultRequestHandler)
    assert isinstance(result, Task)
    assert result.status.state == TaskState.TASK_STATE_COMPLETED
    assert result.artifacts[0].parts[0].text == "A2A answer"
    assert agent.calls[0][0] == "request through SDK handler"


async def test_default_handler_isolates_tasks_for_same_user_in_different_tenants(
    policy: PolicyManager,
) -> None:
    handler = create_a2a_handler(_Agent(policy), policy, _card())  # type: ignore[arg-type]
    owner = _caller(tenant="engineering")
    other_tenant = _caller(tenant="support")
    try:
        result = await invoke_in_process(
            handler,
            SendMessageRequest(message=_user_message(Part(text="Review this report"))),
            owner,
        )
        assert isinstance(result, Task)
        query = GetTaskRequest(id=result.id)
        list_query = ListTasksRequest()
        assert await handler.on_get_task(query, owner) == result
        own_page = await handler.on_list_tasks(list_query, owner)
        assert [task.id for task in own_page.tasks] == [result.id]

        with pytest.raises(TaskNotFoundError):
            await handler.on_get_task(query, other_tenant)
        other_page = await handler.on_list_tasks(list_query, other_tenant)
        assert not other_page.tasks
    finally:
        await handler.aclose()


async def test_handler_accepts_an_application_owned_task_store(
    policy: PolicyManager,
) -> None:
    task_store = InMemoryTaskStore()
    handler = create_a2a_handler(
        _Agent(policy),  # type: ignore[arg-type]
        policy,
        _card(),
        task_store=task_store,
    )
    try:
        assert isinstance(handler, DefaultRequestHandler)
        assert handler.task_store is task_store
    finally:
        await handler.aclose()


async def test_executor_rejects_missing_message(policy: PolicyManager) -> None:
    from a2a.types import InvalidParamsError

    executor = AgloomAgentExecutor(_Agent(policy), policy)  # type: ignore[arg-type]

    with pytest.raises(InvalidParamsError, match="no message"):
        await executor.execute(_context(), _CaptureQueue())


async def test_executor_rejects_empty_text_and_missing_parts(
    policy: PolicyManager,
) -> None:
    from a2a.types import InvalidParamsError

    executor = AgloomAgentExecutor(_Agent(policy), policy)  # type: ignore[arg-type]
    for message in (_user_message(), _user_message(Part(text=""))):
        with pytest.raises(InvalidParamsError):
            await executor.execute(_context(message), _CaptureQueue())


@_require_canonical_inputs
async def test_remote_tool_maps_sdk_request_and_extracts_message_response() -> None:
    client = _MockA2AClient(
        responses=[
            StreamResponse(
                message=Message(
                    message_id="remote-message",
                    role=Role.ROLE_AGENT,
                    parts=[Part(text="remote answer")],
                )
            )
        ]
    )
    client_context = ClientCallContext(timeout=5)
    tool = a2a_send_message_tool(
        A2ASendMessageToolConfig(client=client, client_context=client_context)  # type: ignore[arg-type]
    )

    result = await tool.ainvoke(
        {
            "text": "hello remote",
            "context_id": "remote-context",
            "task_id": "existing-task",
        }
    )

    request, received_context = client.requests[0]
    assert isinstance(request, SendMessageRequest)
    assert request.message.role == Role.ROLE_USER
    assert request.message.parts[0].text == "hello remote"
    assert request.message.context_id == "remote-context"
    assert request.message.task_id == "existing-task"
    assert request.message.message_id
    assert received_context is client_context
    assert '"messageId": "remote-message"' in result
    assert "remote answer" in result


async def test_remote_tool_aggregates_sdk_task_artifacts_and_status() -> None:
    client = _MockA2AClient(
        responses=[
            StreamResponse(
                task=Task(
                    id="remote-task",
                    context_id="remote-context",
                    status=TaskStatus(state=TaskState.TASK_STATE_WORKING),
                    artifacts=[
                        Artifact(
                            artifact_id="initial",
                            name="initial",
                            parts=[Part(text="initial content")],
                        )
                    ],
                )
            ),
            StreamResponse(
                artifact_update=TaskArtifactUpdateEvent(
                    task_id="remote-task",
                    context_id="remote-context",
                    artifact=Artifact(
                        artifact_id="answer",
                        name="response",
                        parts=[Part(text="part one")],
                    ),
                    append=False,
                )
            ),
            StreamResponse(
                artifact_update=TaskArtifactUpdateEvent(
                    task_id="remote-task",
                    context_id="remote-context",
                    artifact=Artifact(
                        artifact_id="answer",
                        name="updated response",
                        description="response description",
                        metadata=Struct(fields={"source": Value(string_value="test")}),
                        extensions=["example.extension"],
                        parts=[Part(text=" part two")],
                    ),
                    append=True,
                    last_chunk=True,
                )
            ),
            StreamResponse(
                artifact_update=TaskArtifactUpdateEvent(
                    task_id="remote-task",
                    context_id="remote-context",
                    artifact=Artifact(
                        artifact_id="answer",
                        parts=[Part(text=" part three")],
                    ),
                    append=True,
                )
            ),
            StreamResponse(
                status_update=TaskStatusUpdateEvent(
                    task_id="remote-task",
                    context_id="remote-context",
                    status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED),
                )
            ),
        ]
    )
    tool = a2a_send_message_tool(client)  # type: ignore[arg-type]

    result = await tool.ainvoke({"text": "request"})
    task = json.loads(result)

    assert task["id"] == "remote-task"
    assert task["contextId"] == "remote-context"
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    artifacts = {artifact["artifactId"]: artifact for artifact in task["artifacts"]}
    assert artifacts["initial"]["parts"][0]["text"] == "initial content"
    assert artifacts["answer"]["name"] == "updated response"
    assert artifacts["answer"]["description"] == "response description"
    assert artifacts["answer"]["metadata"]["source"] == "test"
    assert artifacts["answer"]["extensions"] == ["example.extension"]
    assert [part["text"] for part in artifacts["answer"]["parts"]] == [
        "part one",
        " part two",
        " part three",
    ]


async def test_remote_tool_propagates_client_errors_and_rejects_empty_stream() -> None:
    client_error = RuntimeError("remote connection failed")
    tool = a2a_send_message_tool(
        _MockA2AClient(error=client_error)  # type: ignore[arg-type]
    )

    with pytest.raises(RuntimeError, match="remote connection failed"):
        await tool.ainvoke({"text": "request"})

    empty_tool = a2a_send_message_tool(_MockA2AClient())  # type: ignore[arg-type]
    with pytest.raises(InvalidAgentResponseError, match="without a message or task"):
        await empty_tool.ainvoke({"text": "request"})

    oversized_tool = a2a_send_message_tool(
        _MockA2AClient(
            responses=[
                StreamResponse(
                    message=Message(
                        role=Role.ROLE_AGENT,
                        parts=[Part(text="x" * 65_000)],
                    )
                )
            ]
        )  # type: ignore[arg-type]
    )
    with pytest.raises(InvalidAgentResponseError, match="output size limit"):
        await oversized_tool.ainvoke({"text": "request"})


async def test_remote_tool_requires_async_invocation() -> None:
    remote_tool = a2a_send_message_tool(_MockA2AClient())  # type: ignore[arg-type]
    with pytest.raises(ConfigurationError, match="asynchronous"):
        remote_tool.invoke({"text": "request"})
    assert runs_only_asynchronously(remote_tool)


async def test_remote_tool_rejects_malformed_stream_events() -> None:
    message = StreamResponse(message=Message(role=Role.ROLE_AGENT))
    task = StreamResponse(task=Task(id="task", context_id="context"))
    cases: list[tuple[list[object], str]] = [
        (["not an SDK response"], "non-SDK StreamResponse"),
        ([StreamResponse()], "without a payload"),
        ([message, message], "mixed or repeated"),
        ([message, task], "mixed message and task"),
        (
            [
                message,
                StreamResponse(
                    status_update=TaskStatusUpdateEvent(task_id="t", context_id="c")
                ),
            ],
            "mixed message and task",
        ),
        (
            [
                message,
                StreamResponse(
                    artifact_update=TaskArtifactUpdateEvent(task_id="t", context_id="c")
                ),
            ],
            "mixed message and task",
        ),
        (
            [
                task,
                StreamResponse(
                    status_update=TaskStatusUpdateEvent(
                        task_id="other-task",
                        context_id="context",
                        status=TaskStatus(state=TaskState.TASK_STATE_WORKING),
                    )
                ),
            ],
            "task ID changed",
        ),
        (
            [
                task,
                StreamResponse(
                    status_update=TaskStatusUpdateEvent(
                        task_id="task",
                        context_id="other-context",
                        status=TaskStatus(state=TaskState.TASK_STATE_WORKING),
                    )
                ),
            ],
            "context ID changed",
        ),
        (
            [
                StreamResponse(
                    status_update=TaskStatusUpdateEvent(
                        status=TaskStatus(state=TaskState.TASK_STATE_WORKING)
                    )
                )
            ],
            "requires task and context IDs",
        ),
        (
            [
                StreamResponse(
                    artifact_update=TaskArtifactUpdateEvent(
                        task_id="task",
                        context_id="context",
                        artifact=Artifact(parts=[Part(text="missing id")]),
                    )
                )
            ],
            "artifact response requires an artifact ID",
        ),
    ]

    for responses, expected_error in cases:
        remote_tool = a2a_send_message_tool(
            _MockA2AClient(responses=responses)  # type: ignore[arg-type]
        )
        with pytest.raises(InvalidAgentResponseError, match=expected_error):
            await remote_tool.ainvoke({"text": "request"})


async def test_remote_tool_rejects_excessive_stream_and_artifact_counts() -> None:
    status = lambda: StreamResponse(  # noqa: E731
        status_update=TaskStatusUpdateEvent(
            task_id="task",
            context_id="context",
            status=TaskStatus(state=TaskState.TASK_STATE_WORKING),
        )
    )
    too_many_events = a2a_send_message_tool(
        _MockA2AClient(responses=[status() for _ in range(129)])  # type: ignore[arg-type]
    )
    with pytest.raises(InvalidAgentResponseError, match="stream event limit"):
        await too_many_events.ainvoke({"text": "request"})

    too_many_artifacts = a2a_send_message_tool(
        _MockA2AClient(
            responses=[
                StreamResponse(
                    artifact_update=TaskArtifactUpdateEvent(
                        task_id="task",
                        context_id="context",
                        artifact=Artifact(
                            artifact_id=f"artifact-{index}",
                            parts=[Part(text="content")],
                        ),
                    )
                )
                for index in range(17)
            ]
        )  # type: ignore[arg-type]
    )
    with pytest.raises(InvalidAgentResponseError, match="artifact limit"):
        await too_many_artifacts.ainvoke({"text": "request"})


async def test_remote_tool_rejects_oversized_aggregated_task() -> None:
    responses = [
        StreamResponse(
            artifact_update=TaskArtifactUpdateEvent(
                task_id="task",
                context_id="context",
                artifact=Artifact(
                    artifact_id=f"artifact-{index}",
                    parts=[Part(text="x" * 35_000)],
                ),
            )
        )
        for index in range(2)
    ]
    remote_tool = a2a_send_message_tool(
        _MockA2AClient(responses=responses)  # type: ignore[arg-type]
    )

    with pytest.raises(InvalidAgentResponseError, match="output size limit"):
        await remote_tool.ainvoke({"text": "request"})


async def test_remote_tool_accepts_status_before_task() -> None:
    remote_tool = a2a_send_message_tool(
        _MockA2AClient(
            responses=[
                StreamResponse(
                    status_update=TaskStatusUpdateEvent(
                        task_id="task",
                        context_id="context",
                        status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED),
                    )
                )
            ]
        )  # type: ignore[arg-type]
    )

    result = json.loads(await remote_tool.ainvoke({"text": "request"}))

    assert result["id"] == "task"
    assert result["status"]["state"] == "TASK_STATE_COMPLETED"


@pytest.mark.parametrize(
    ("content", "expected", "error"),
    [
        (
            [{"type": "text", "text": "first"}, {"type": "text", "text": "second"}],
            "first\nsecond",
            None,
        ),
        ([{"type": "image", "url": "not text"}], None, "supports text content"),
        (["not a text block"], None, "supports text content"),
        ([{"type": "text"}], None, "contain string text"),
        ([{"type": "text", "text": 12}], None, "contain string text"),
        (42, None, "supports text content"),
    ],
)
async def test_executor_handles_structured_and_invalid_ai_content(
    policy: PolicyManager,
    content: Any,
    expected: str | None,
    error: str | None,
) -> None:
    response = AIMessage.model_construct(content=content)
    executor = AgloomAgentExecutor(
        _Agent(policy, response=response),  # type: ignore[arg-type]
        policy,
    )
    queue = _CaptureQueue()

    if error is not None:
        with pytest.raises(InvalidAgentResponseError, match=error):
            await executor.execute(_context(_user_message(Part(text="hello"))), queue)
        return

    await executor.execute(_context(_user_message(Part(text="hello"))), queue)
    assert queue.events[1].artifact.parts[0].text == expected  # type: ignore[union-attr]


async def test_executor_rejects_non_ai_message_output(policy: PolicyManager) -> None:
    executor = AgloomAgentExecutor(
        _Agent(policy, response="not an AIMessage"),  # type: ignore[arg-type]
        policy,
    )
    with pytest.raises(InvalidAgentResponseError, match="must return a LangChain"):
        await executor.execute(
            _context(_user_message(Part(text="hello"))), _CaptureQueue()
        )


# --- Authentication, authorization, and caller isolation ---


async def test_executor_rejects_unauthenticated_callers_by_default(
    policy: PolicyManager,
) -> None:
    from a2a.types import InvalidRequestError

    agent = _Agent(policy)
    executor = AgloomAgentExecutor(agent, policy)  # type: ignore[arg-type]
    anonymous = ServerCallContext()

    with pytest.raises(InvalidRequestError, match="must be authenticated"):
        await executor.execute(
            _context(_user_message(Part(text="hi")), call_context=anonymous),
            _CaptureQueue(),
        )
    with pytest.raises(InvalidRequestError, match="must be authenticated"):
        await executor.cancel(_context(call_context=anonymous), _CaptureQueue())
    assert agent.calls == []

    open_executor = AgloomAgentExecutor(
        agent,  # type: ignore[arg-type]
        policy,
        allow_anonymous=True,
    )
    await open_executor.execute(
        _context(_user_message(Part(text="hi")), call_context=anonymous),
        _CaptureQueue(),
    )
    assert len(agent.calls) == 1


async def test_executor_applies_sync_and_async_authorization_fail_closed(
    policy: PolicyManager,
) -> None:
    from a2a.types import InvalidRequestError

    agent = _Agent(policy)

    async def only_alice(context: ServerCallContext) -> bool:
        return context.user.user_name == "alice"

    executor = AgloomAgentExecutor(
        agent,  # type: ignore[arg-type]
        policy,
        authorize=only_alice,
    )
    await executor.execute(_context(_user_message(Part(text="ok"))), _CaptureQueue())
    with pytest.raises(InvalidRequestError, match="not authorized"):
        await executor.execute(
            _context(_user_message(Part(text="no")), call_context=_caller("bob")),
            _CaptureQueue(),
        )

    truthy = AgloomAgentExecutor(
        agent,  # type: ignore[arg-type]
        policy,
        authorize=lambda _: "yes",  # type: ignore[arg-type,return-value]
    )
    with pytest.raises(InvalidRequestError, match="not authorized"):
        await truthy.cancel(_context(), _CaptureQueue())
    assert [text for text, _ in agent.calls] == ["ok"]


def test_thread_ids_are_scoped_to_tenant_user_and_context() -> None:
    ids = {
        _thread_id(_caller("alice"), "shared"),
        _thread_id(_caller("bob"), "shared"),
        _thread_id(_caller("alice", tenant="other"), "shared"),
        _thread_id(_caller("alice"), "other"),
        _thread_id(_caller("a:b"), "c"),
        _thread_id(_caller("a"), "b:c"),
    }
    assert len(ids) == 6
    assert all(value.startswith("a2a:") for value in ids)


async def _answer(
    executor: AgloomAgentExecutor, caller: ServerCallContext, context_id: str
) -> str:
    queue = _CaptureQueue()
    await executor.execute(
        _context(
            _user_message(Part(text="hello")),
            context_id=context_id,
            call_context=caller,
        ),
        queue,
    )
    completed = queue.events[-1]
    assert isinstance(completed, TaskStatusUpdateEvent)
    return completed.status.message.parts[0].text


def _persistent_agent(
    policy: PolicyManager, saver: InMemorySaver | None
) -> tuple[Any, list[str]]:
    threads: list[str] = []

    def authorize(thread_id: str) -> bool:
        threads.append(thread_id)
        return thread_id.startswith("a2a:")

    def respond(call: Any) -> str:
        return f"turns={sum(message.type == 'human' for message in call.messages)}"

    agent = create_agent(
        AgentConfig(
            model=ScriptedChatModel(responder=respond),
            topology=TopologyConfig(pattern="react"),
            policy=policy,
            checkpoint=CheckpointConfig(checkpointer=saver, authorizer=authorize)
            if saver is not None
            else CheckpointConfig(),
        )
    )
    return agent, threads


async def test_checkpointed_executor_keeps_history_per_tenant_user_and_context(
    policy: PolicyManager,
) -> None:
    saver = InMemorySaver()
    agent, threads = _persistent_agent(policy, saver)
    executor = AgloomAgentExecutor(agent, policy, require_history=True)
    alice, bob = _caller("alice"), _caller("bob")
    tenant = _caller("alice", tenant="other")

    assert await _answer(executor, alice, "shared") == "turns=1"
    assert await _answer(executor, alice, "shared") == "turns=2"
    assert await _answer(executor, bob, "shared") == "turns=1"
    assert await _answer(executor, tenant, "shared") == "turns=1"
    assert await _answer(executor, alice, "other") == "turns=1"
    assert set(threads) == {
        _thread_id(caller, context)
        for caller, context in (
            (alice, "shared"),
            (bob, "shared"),
            (tenant, "shared"),
            (alice, "other"),
        )
    }

    restarted, _ = _persistent_agent(policy, saver)
    recovered = AgloomAgentExecutor(restarted, policy, require_history=True)
    assert await _answer(recovered, alice, "shared") == "turns=3"
    denied = AgloomAgentExecutor(
        agent, policy, authorize=lambda caller: caller.user.user_name == "alice"
    )
    with pytest.raises(InvalidRequestError, match="not authorized"):
        await _answer(denied, bob, "shared")
    assert await _answer(executor, bob, "shared") == "turns=2"


async def test_executor_without_checkpointer_is_stateless_unless_history_required(
    policy: PolicyManager,
) -> None:
    agent, _ = _persistent_agent(policy, None)
    assert not agent.persistent
    with pytest.raises(ConfigurationError, match="require_history"):
        AgloomAgentExecutor(agent, policy, require_history=True)
    with pytest.raises(ConfigurationError, match="require_history"):
        create_a2a_handler(agent, policy, _card(), require_history=True)
    executor = AgloomAgentExecutor(agent, policy)
    assert await _answer(executor, _caller(), "shared") == "turns=1"
    assert await _answer(executor, _caller(), "shared") == "turns=1"
    fake = _Agent(policy, persistent=False)
    await AgloomAgentExecutor(fake, policy).execute(  # type: ignore[arg-type]
        _context(_user_message(Part(text="hi"))), _CaptureQueue()
    )
    assert fake.calls == [("hi", {})]


def test_a2a_user_requires_a_name() -> None:
    assert A2AUser("alice").is_authenticated
    with pytest.raises(ConfigurationError, match="must not be empty"):
        A2AUser("")


# --- Agent cards and handler configuration ---


def test_agent_card_matches_executor_modes_and_copies_skills() -> None:
    skill = AgentSkill(id="answer", name="Answer", description="Answers", tags=["qa"])
    card = create_a2a_agent_card(
        name="Agloom",
        description="Answers questions",
        url="http://agloom.test/a2a",
        version="3.0.0",
        skills=[skill],
    )

    assert card.supported_interfaces[0].protocol_binding == "JSONRPC"
    assert card.supported_interfaces[0].protocol_version == "1.0"
    assert list(card.default_input_modes) == ["text/plain"]
    assert list(card.default_output_modes) == ["text/plain"]
    assert card.capabilities.streaming
    assert not card.capabilities.push_notifications
    assert list(card.skills[0].input_modes) == ["text/plain"]
    assert list(skill.input_modes) == []

    explicit = AgentSkill(
        id="x",
        name="X",
        description="X",
        tags=["x"],
        input_modes=["text/plain"],
        output_modes=["text/plain"],
    )
    card = create_a2a_agent_card(
        name="A", description="B", url="http://a/a2a", version="1", skills=[explicit]
    )
    assert list(card.skills[0].input_modes) == ["text/plain"]
    assert list(card.skills[0].output_modes) == ["text/plain"]
    for modes in (
        {"input_modes": ["text/markdown"]},
        {"output_modes": ["text/plain", "image/png"]},
        {"input_modes": ["application/octet-stream"], "output_modes": ["audio/wav"]},
    ):
        unsupported = AgentSkill(id="u", name="U", description="U", **modes)
        with pytest.raises(ConfigurationError, match="'u' declares unsupported"):
            create_a2a_agent_card(
                name="A",
                description="B",
                url="http://a/a2a",
                version="1",
                skills=[explicit, unsupported],
            )
    custom = explicit
    with pytest.raises(ConfigurationError, match="must not be empty"):
        create_a2a_agent_card(
            name="", description="d", url="u", version="1", skills=[custom]
        )
    with pytest.raises(ConfigurationError, match="at least one skill"):
        create_a2a_agent_card(
            name="n", description="d", url="u", version="1", skills=[]
        )


async def test_push_notifications_require_sdk_store_and_sender(
    policy: PolicyManager,
) -> None:
    from a2a.server.tasks import (
        BasePushNotificationSender,
        InMemoryPushNotificationConfigStore,
    )

    card = create_a2a_agent_card(
        name="A",
        description="B",
        url="http://agloom.test/a2a",
        version="1",
        skills=[_SKILL],
        push_notifications=True,
    )
    with pytest.raises(ConfigurationError, match="push_config_store"):
        create_a2a_handler(_Agent(policy), policy, card)  # type: ignore[arg-type]

    store = InMemoryPushNotificationConfigStore()
    async with httpx.AsyncClient() as http:
        handler = create_a2a_handler(
            _Agent(policy),  # type: ignore[arg-type]
            policy,
            card,
            push_config_store=store,
            push_sender=BasePushNotificationSender(http, store),
        )
        await handler.aclose()


# --- Remote A2A interoperability over HTTP with the official SDK client ---

_BASE_URL = "http://agloom.test"
_SKILL = AgentSkill(id="answer", name="Answer", description="Answers", tags=["qa"])
_TOKENS = {"Bearer alice-token": "alice", "Bearer bob-token": "bob"}


class _BearerBackend(AuthenticationBackend):
    async def authenticate(
        self, conn: HTTPConnection
    ) -> tuple[AuthCredentials, SimpleUser] | None:
        user = _TOKENS.get(conn.headers.get("authorization", ""))
        if user is None:
            return None
        return AuthCredentials(["a2a"]), SimpleUser(user)


def _app(handler: DefaultRequestHandler, card: AgentCard) -> Starlette:
    return Starlette(
        routes=[
            *create_agent_card_routes(card),
            *create_jsonrpc_routes(handler, "/a2a"),
        ],
        middleware=[Middleware(AuthenticationMiddleware, backend=_BearerBackend())],
    )


def _remote_card() -> AgentCard:
    return create_a2a_agent_card(
        name="Remote Agloom",
        description="Remote test agent",
        url=f"{_BASE_URL}/a2a",
        version="3.0.0",
        skills=[_SKILL],
    )


@asynccontextmanager
async def _remote_client(
    app: Starlette, token: str | None, *, streaming: bool = True
) -> AsyncIterator[Client]:
    headers = {"Authorization": token} if token else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=_BASE_URL, headers=headers
    ) as http:
        client = await create_client(
            _BASE_URL,
            client_config=ClientConfig(httpx_client=http, streaming=streaming),
        )
        try:
            yield client
        finally:
            await client.close()


@pytest.mark.parametrize("streaming", [True, False])
async def test_remote_agent_round_trip_over_http_with_sdk_client(
    policy: PolicyManager, streaming: bool
) -> None:
    agent = _Agent(policy)
    card = _remote_card()
    handler = create_a2a_handler(agent, policy, card)  # type: ignore[arg-type]
    try:
        async with _remote_client(
            _app(handler, card), "Bearer alice-token", streaming=streaming
        ) as client:
            tool = a2a_send_message_tool(client)
            result = json.loads(await tool.ainvoke({"text": "hello over http"}))
    finally:
        await handler.aclose()

    assert result["status"]["state"] == "TASK_STATE_COMPLETED"
    assert result["artifacts"][0]["parts"][0]["text"] == "A2A answer"
    assert agent.calls[0][0] == "hello over http"
    expected = _thread_id(_caller("alice"), result["contextId"])
    assert agent.calls[0][1]["configurable"]["thread_id"] == expected


async def test_remote_agent_rejects_unauthenticated_http_callers(
    policy: PolicyManager,
) -> None:
    agent = _Agent(policy)
    card = _remote_card()
    handler = create_a2a_handler(agent, policy, card)  # type: ignore[arg-type]
    try:
        async with _remote_client(_app(handler, card), None) as client:
            tool = a2a_send_message_tool(client)
            with pytest.raises(Exception, match="must be authenticated"):
                await tool.ainvoke({"text": "anonymous"})
    finally:
        await handler.aclose()
    assert agent.calls == []


async def test_remote_tasks_are_isolated_between_authenticated_users(
    policy: PolicyManager,
) -> None:
    card = _remote_card()
    handler = create_a2a_handler(_Agent(policy), policy, card)  # type: ignore[arg-type]
    app = _app(handler, card)
    try:
        async with _remote_client(app, "Bearer alice-token") as alice:
            task = json.loads(
                await a2a_send_message_tool(alice).ainvoke({"text": "private"})
            )
            own = await alice.get_task(GetTaskRequest(id=task["id"]))
            assert own.id == task["id"]
        async with _remote_client(app, "Bearer bob-token") as bob:
            with pytest.raises(Exception, match=r"(?i)not found"):
                await bob.get_task(GetTaskRequest(id=task["id"]))
    finally:
        await handler.aclose()


async def test_sdk_otel_plugin_propagates_w3c_trace_into_agloom_spans(
    barrier_store: SQLiteRuntimeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a2a import plugins
    from a2a.plugins import manager as plugin_manager
    from a2a.plugins.otel import OpenTelemetryPlugin
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )
    from opentelemetry.trace import SpanKind

    from agloom.observability.events import EventName
    from agloom.observability.opentelemetry import OpenTelemetryObserver

    exporter = InMemorySpanExporter()
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    managed = plugins.sequential(OpenTelemetryPlugin(tracer_provider=provider))
    monkeypatch.setattr(plugin_manager, "_global_manager", managed)

    policy = PolicyManager(
        policy=RuntimePolicy(version="a2a-otel", rules=()),
        store=barrier_store,
        namespace="a2a-tests",
    )
    agent = create_agent(
        AgentConfig(
            model=ScriptedChatModel(responder=lambda _: "traced answer"),
            topology=TopologyConfig(pattern="react"),
            policy=policy,
            observability=ObservabilityConfig(
                observers=[OpenTelemetryObserver(tracer_provider=provider)]
            ),
        )
    )
    card = _remote_card()
    handler = create_a2a_handler(agent, policy, card, plugins=managed)
    try:
        async with _remote_client(_app(handler, card), "Bearer alice-token") as client:
            result = json.loads(
                await a2a_send_message_tool(client).ainvoke({"text": "trace me"})
            )
    finally:
        await handler.aclose()

    assert result["status"]["state"] == "TASK_STATE_COMPLETED"
    spans = exporter.get_finished_spans()
    by_kind = {span.kind: span for span in spans if span.name == "SendStreamingMessage"}
    client_span = by_kind[SpanKind.CLIENT]
    server_span = by_kind[SpanKind.SERVER]
    (execution,) = [span for span in spans if span.name == "agloom.execution"]
    trace_id = client_span.context.trace_id  # type: ignore[union-attr]
    assert server_span.context.trace_id == trace_id  # type: ignore[union-attr]
    assert server_span.parent.span_id == client_span.context.span_id  # type: ignore[union-attr]
    assert execution.context.trace_id == trace_id  # type: ignore[union-attr]
    assert execution.parent.span_id == server_span.context.span_id  # type: ignore[union-attr]
    run_events = [
        span
        for span in spans
        if span.name == "agloom.event"
        and span.attributes
        and span.attributes["agloom.event.name"] != EventName.AGENT_CREATED
    ]
    assert run_events
    assert all(
        span.parent.span_id == execution.context.span_id  # type: ignore[union-attr]
        for span in run_events
    )
    assert "trace me" not in repr([span.attributes for span in spans])
