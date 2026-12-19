import subprocess
import sys

import pytest
from pydantic import ValidationError
from xstructured import ParserRequest

from agloom import (
    AgentConfig,
    CapabilityExecutionRequest,
    CapabilityResolutionError,
    CapabilityRouteRequest,
    ConfigurationError,
    LoopInvocationRequest,
    PolicyExecutionRequest,
    ResumeRequest,
    StructuredOutputConfig,
    TopologyConfig,
    create_agent,
)
from helpers import ScriptedChatModel


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (ResumeRequest, {"config": "not a runnable configuration"}),
        (CapabilityRouteRequest, {"task": 7}),
        (CapabilityExecutionRequest, {"name": " \t"}),
        (CapabilityExecutionRequest, {"input": {}}),
        (LoopInvocationRequest, {"context": {}}),
        (
            PolicyExecutionRequest,
            {"tool_name": "tool", "arguments": {}, "operation": 0},
        ),
        (StructuredOutputConfig, {"parser": 0}),
    ],
)
def test_request_validation(model, payload) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(payload)


async def test_agent_legacy_calls_warn_and_keep_behavior(model) -> None:
    agent = create_agent(
        AgentConfig(
            model=model(None, "completed", "completed"),
            topology=TopologyConfig(pattern="react"),
        )
    )

    with pytest.warns(DeprecationWarning, match="CapabilityRouteRequest"):
        assert agent.route_capabilities(
            task="check status"
        ) == agent.route_capabilities(CapabilityRouteRequest(task="check status"))
    with (
        pytest.warns(DeprecationWarning, match="ResumeRequest"),
        pytest.raises(ConfigurationError, match="checkpoint"),
    ):
        agent.resume(config={"configurable": {"thread_id": "unconfigured"}})
    with pytest.warns(DeprecationWarning, match="LoopInvocationRequest"):
        assert agent.invoke_loop("status").result.content == "completed"
    with pytest.warns(DeprecationWarning, match="LoopInvocationRequest"):
        assert (await agent.ainvoke_loop("status")).result.content == "completed"
    with (
        pytest.warns(DeprecationWarning, match="CapabilityExecutionRequest"),
        pytest.raises(CapabilityResolutionError),
    ):
        agent.execute_capability(name="not-registered")


def test_request_and_legacy_inputs_cannot_be_mixed() -> None:
    agent = create_agent(AgentConfig(model=ScriptedChatModel()))
    with pytest.raises(TypeError, match="cannot be combined"):
        agent.invoke_loop(LoopInvocationRequest(input="status"), {})
    with pytest.raises(TypeError, match="cannot be combined"):
        agent.resume(ResumeRequest(config={}), False)
    with pytest.raises(TypeError, match="cannot be combined"):
        agent.execute_capability(CapabilityExecutionRequest(name="status"), {})
    with pytest.raises(TypeError, match="cannot be combined"):
        agent.with_structured_output(
            StructuredOutputConfig(parser=ParserRequest(target=str)),
            inject_instructions=False,
        )


def test_legacy_structured_output_retains_instruction_options() -> None:
    agent = create_agent(AgentConfig(model=ScriptedChatModel()))
    with pytest.warns(DeprecationWarning, match="StructuredOutputConfig"):
        legacy = agent.with_structured_output(str, inject_instructions=False)
    canonical = agent.with_structured_output(
        StructuredOutputConfig(
            parser=ParserRequest(target=str), inject_instructions=False
        )
    )
    assert legacy.instructions == canonical.instructions


def test_dir_is_complete_without_loading_deferred_modules() -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
import agloom
import agloom.integrations as integrations

before = set(sys.modules)
assert 'agloom.a2a' not in before
assert 'agloom.integrations.middleware' not in before
assert set(agloom.__all__) <= set(dir(agloom))
assert set(integrations.__all__) <= set(dir(integrations))
assert set(sys.modules) == before
from agloom import Agent, ResumeRequest
assert agloom.Agent is Agent
assert agloom.ResumeRequest is ResumeRequest
""",
        ],
        check=True,
        timeout=30,
    )
