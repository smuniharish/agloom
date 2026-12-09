"""The public construction API."""

from __future__ import annotations

from collections.abc import Sequence

from langchain_core.tools import BaseTool

from agloom.agent.agent import Agent, AgentSettings
from agloom.capabilities.providers import (
    application_descriptors,
    may_be_mcp_tool_name,
    to_tool,
    tool_descriptors,
)
from agloom.capabilities.registry import InMemoryCapabilityRegistry
from agloom.capabilities.router import DefaultCapabilityRouter
from agloom.compiler.compiler import ArchitectureCompiler
from agloom.config import AgentConfig
from agloom.errors import ConfigurationError
from agloom.loop.controller import DefaultLoopController
from agloom.loop.evaluator import DefaultLoopEvaluator, ModelLoopEvaluator
from agloom.loop.observer import DefaultLoopObserver
from agloom.observability.base import compose_observers
from agloom.policy._arguments import InvalidArguments, may_be_string, policy_schema
from agloom.policy.manager import PolicyManager
from agloom.strategy.engine import StrategyEngine


def create_agent(config: AgentConfig) -> Agent:
    """Create an agent that selects DIRECT execution or one of eight topologies.

    Args:
        config: The agent configuration; see [`AgentConfig`][agloom.AgentConfig].

    Raises:
        ConfigurationError: If the tools and policy are inconsistent, for
            example when the policy cannot judge the arguments of a tool it
            governs. Invalid sections are rejected earlier, when `AgentConfig`
            is validated.
        CompilationError: If an explicitly selected topology cannot be
            compiled, for example because a breakpoint names an unknown node.
    """
    if not isinstance(config, AgentConfig):
        raise ConfigurationError("create_agent requires an AgentConfig")
    topology = config.topology
    capabilities = config.capabilities
    checkpoint = config.checkpoint
    loop = config.loop
    policy = config.policy
    resolved_tools = tuple(to_tool(tool) for tool in config.tools)
    middleware_tools = tuple(
        tool for item in config.middleware for tool in getattr(item, "tools", ())
    )
    _require_unique(
        "tool", [tool.name for tool in (*resolved_tools, *middleware_tools)]
    )
    if policy is not None:
        configured = {
            *(tool.name for tool in (*resolved_tools, *middleware_tools)),
            *capabilities.objects,
            *(capabilities.registry.names if capabilities.registry is not None else ()),
        }
        unknown = sorted(
            name
            for name in set(policy.consequential) - configured
            # MCP tools are discovered at run time; only names an MCP tool
            # can have are deferred to the runtime catalog.
            if capabilities.mcp is None or not may_be_mcp_tool_name(name)
        )
        if unknown:
            raise ConfigurationError(
                f"consequential tools are not configured: {unknown}"
            )
        resolved_tools = tuple(
            tool for tool in resolved_tools if policy.visible(tool.name)
        )
        middleware_tools = tuple(
            tool for tool in middleware_tools if policy.visible(tool.name)
        )
    registry = capabilities.registry or InMemoryCapabilityRegistry()
    for descriptor in (
        *tool_descriptors(resolved_tools),
        *tool_descriptors(middleware_tools, provider="middleware"),
        *application_descriptors(dict(capabilities.objects)),
    ):
        registry.register(descriptor)
    if policy is not None:
        _check_governed_tools(
            policy,
            [
                descriptor.value
                for descriptor in registry.descriptors()
                if isinstance(descriptor.value, BaseTool)
            ],
        )
    explainability = config.observability.explainability
    instrument = explainability.instrument if explainability is not None else None
    evaluator = loop.evaluator
    if evaluator is None:
        evaluator = (
            ModelLoopEvaluator(config.model, instrument=instrument)
            if loop.policy.max_iterations > 1 and loop.observer is None
            else DefaultLoopEvaluator()
        )
    settings = AgentSettings(
        model=config.model,
        tools=resolved_tools,
        system_prompt=config.system_prompt,
        pattern=topology.pattern,
        composition=topology.composition,
        workers=topology.workers,
        stages=topology.stages,
        max_reflections=topology.max_reflections,
        limits=config.limits,
        registry=registry,
        router=capabilities.router or DefaultCapabilityRouter(),
        mcp=capabilities.mcp,
        middleware=config.middleware,
        policy=policy,
        checkpointer=checkpoint.checkpointer,
        checkpoint_authorizer=checkpoint.authorizer,
        interrupt_before=checkpoint.interrupt_before,
        interrupt_after=checkpoint.interrupt_after,
        loop_policy=loop.policy,
        loop_observer=loop.observer or DefaultLoopObserver(),
        loop_evaluator=evaluator,
        loop_controller=loop.controller or DefaultLoopController(),
        feedback=config.feedback,
        refresh=config.refresh,
        explainability=explainability,
        observers=compose_observers(config.observability.observers),
        strategy=topology.strategy or StrategyEngine(),
        compiler=topology.compiler or ArchitectureCompiler(),
    )
    return Agent(settings)


def _require_unique(kind: str, names: Sequence[str]) -> None:
    if len(set(names)) != len(names):
        raise ConfigurationError(f"{kind} names must be unique")


def _check_governed_tools(policy: PolicyManager, tools: Sequence[BaseTool]) -> None:
    for tool in tools:
        try:
            schema = policy_schema(tool)
        except InvalidArguments as error:
            raise ConfigurationError(
                f"the policy cannot judge the arguments of {tool.name!r}: {error}; "
                "declare them with a Pydantic v2 model or a JSON schema"
            ) from error
        selector = policy.consequential.get(tool.name)
        if isinstance(selector, str) and not may_be_string(schema, selector):
            raise ConfigurationError(
                f"the idempotency key {selector!r} of {tool.name!r} must be a string "
                "argument of the tool"
            )
