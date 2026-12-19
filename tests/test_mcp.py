"""MCP capabilities through mcp-capability-router and an in-process FastMCP server."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from agentbarrier.runtime import (
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)
from fastmcp import FastMCP
from mcp_capability_router import MCPRuntime, RefreshPolicy, RegisterServerRequest

from agloom import (
    AgentConfig,
    CapabilityConfig,
    CapabilityExecutionRequest,
    CapabilityKind,
    CapabilityResolutionError,
    CapabilityRouteRequest,
    ConfigurationError,
    ObservabilityConfig,
    PolicyManager,
    TopologyConfig,
    create_agent,
)
from agloom.capabilities.providers import MCPCapability, mcp_descriptors, mcp_tool_name
from helpers import Call, ScriptedChatModel, tool_call

restarts: list[str] = []


def build_server() -> FastMCP:
    server = FastMCP("ops")

    @server.tool
    def service_status(service: str) -> str:
        """Return the status of a service."""
        return f"{service} is healthy"

    @server.tool
    def restart(service: str) -> str:
        """Restart a service."""
        restarts.append(service)
        return f"{service} restarted"

    @server.tool
    def wipe_disk() -> str:
        """Erase every disk."""
        return "never"

    @server.resource("docs://runbook")
    def runbook() -> str:
        """The incident runbook."""
        return "Restart, then verify health."

    @server.prompt
    def triage(service: str) -> str:
        """Triage a service."""
        return f"Triage {service} now."

    return server


@pytest.fixture
async def runtime() -> AsyncIterator[MCPRuntime]:
    restarts.clear()
    async with MCPRuntime() as mcp:
        await mcp.register(
            RegisterServerRequest(
                server_id="ops",
                target=build_server(),
                refresh=RefreshPolicy(on_register=True),
            )
        )
        yield mcp


def calling(name: str, args: dict[str, Any]) -> Callable[[Call], Any]:
    def respond(call: Call) -> Any:
        if call.last.type == "tool":
            return f"Done: {call.last.text}"
        return tool_call(name, args)

    return respond


async def test_descriptors(runtime: MCPRuntime) -> None:
    descriptors = {item.name: item for item in await mcp_descriptors(runtime)}
    assert {
        "ops__service_status",
        "ops__restart",
        "mcp:ops:resource:docs://runbook",
    } <= set(descriptors)
    tool = descriptors["ops__service_status"]
    assert tool.kind is CapabilityKind.MCP
    assert tool.model_callable
    assert tool.metadata["mcp_server_id"] == "ops"
    assert not descriptors["mcp:ops:prompt:triage"].model_callable


async def test_agent_routes_and_calls_mcp_tools(
    runtime: MCPRuntime, model: Callable[..., ScriptedChatModel]
) -> None:
    scripted = model(calling("ops__service_status", {"service": "billing"}))
    agent = create_agent(
        AgentConfig(
            model=scripted,
            topology=TopologyConfig(pattern="react"),
            capabilities=CapabilityConfig(mcp=runtime),
        )
    )
    selection = await agent.aroute_capabilities(
        CapabilityRouteRequest(task="check billing")
    )
    assert "ops__service_status" in selection.tool_names
    answer = await agent.ainvoke("Check billing status.")
    assert answer.text == "Done: billing is healthy"
    assert "ops__service_status" in scripted.calls[0].tools
    with pytest.raises(ConfigurationError, match="asynchronous components \\(mcp\\)"):
        agent.invoke("sync")


async def test_execute_mcp_capabilities(
    runtime: MCPRuntime, model: Callable[..., ScriptedChatModel]
) -> None:
    agent = create_agent(
        AgentConfig(model=model(), capabilities=CapabilityConfig(mcp=runtime))
    )
    status = await agent.aexecute_capability(
        CapabilityExecutionRequest(name="ops__service_status", input={"service": "api"})
    )
    assert "api is healthy" in str(status)
    resource = await agent.aexecute_capability(
        CapabilityExecutionRequest(name="mcp:ops:resource:docs://runbook")
    )
    assert "Restart, then verify health." in str(resource)
    prompt = await agent.aexecute_capability(
        CapabilityExecutionRequest(
            name="mcp:ops:prompt:triage", input={"service": "db"}
        )
    )
    assert "Triage db now." in str(prompt)
    with pytest.raises(CapabilityResolutionError, match="do not accept arguments"):
        await agent.aexecute_capability(
            CapabilityExecutionRequest(
                name="mcp:ops:resource:docs://runbook", input={"x": 1}
            )
        )
    handle = MCPCapability(
        runtime, "ops:tool:service_status", "tool", "ops__service_status"
    )
    with pytest.raises(CapabilityResolutionError, match="asynchronous"):
        handle.invoke({"service": "api"})


async def test_mcp_tools_under_policy(
    runtime: MCPRuntime, model: Callable[..., ScriptedChatModel], tmp_path: Path
) -> None:
    store = SQLiteRuntimeStore(str(tmp_path / "mcp.db"))
    try:
        policy = PolicyManager(
            policy=RuntimePolicy(
                version="mcp-v1",
                rules=(
                    PolicyRule(
                        "allow status", PolicyEffect.ALLOW, tool="ops__service_status"
                    ),
                    PolicyRule(
                        "allow restarts", PolicyEffect.ALLOW, tool="ops__restart"
                    ),
                    PolicyRule("no wipes", PolicyEffect.DENY, tool="ops__wipe_disk"),
                ),
            ),
            store=store,
            consequential={"ops__restart": "service"},
            namespace="ops",
        )
        scripted = model(calling("ops__restart", {"service": "api"}))
        agent = create_agent(
            AgentConfig(
                model=scripted,
                topology=TopologyConfig(pattern="react"),
                capabilities=CapabilityConfig(mcp=runtime),
                policy=policy,
            )
        )
        names = (
            await agent.aroute_capabilities(CapabilityRouteRequest(task="anything"))
        ).names
        assert "ops__wipe_disk" not in names
        assert "ops__restart" in names
        first = await agent.ainvoke("Restart api")
        second = await agent.ainvoke("Restart api again")
        assert "api restarted" in first.text
        assert "api restarted" in second.text
        assert restarts == ["api"]
        governed = await agent.aexecute_capability(
            CapabilityExecutionRequest(name="ops__restart", input={"service": "api"})
        )
        assert "api restarted" in str(governed)
        assert restarts == ["api"]
    finally:
        store.close()


@pytest.mark.parametrize(
    ("consequential", "rejected"),
    [
        ({"ops__restart": "service", "refnud": "id"}, "['refnud']"),
        ({"refund": "id"}, "['refund']"),
    ],
)
async def test_mcp_runtime_does_not_hide_unknown_local_consequential_tools(
    runtime: MCPRuntime,
    model: Callable[..., ScriptedChatModel],
    tmp_path: Path,
    consequential: dict[str, str],
    rejected: str,
) -> None:
    store = SQLiteRuntimeStore(str(tmp_path / "typo.db"))
    try:
        policy = PolicyManager(
            policy=RuntimePolicy(version="v1", rules=()),
            store=store,
            consequential=consequential,
            namespace="ops",
        )
        with pytest.raises(ConfigurationError, match=re.escape(rejected)):
            create_agent(
                AgentConfig(
                    model=model(),
                    capabilities=CapabilityConfig(mcp=runtime),
                    policy=policy,
                )
            )
    finally:
        store.close()


async def test_mcp_form_consequential_names_are_deferred_to_the_runtime(
    runtime: MCPRuntime, model: Callable[..., ScriptedChatModel], tmp_path: Path
) -> None:
    store = SQLiteRuntimeStore(str(tmp_path / "mcp-form.db"))
    try:
        digest_form = mcp_tool_name("bad server", "x")
        policy = PolicyManager(
            policy=RuntimePolicy(version="v1", rules=()),
            store=store,
            consequential={"ops__restart": "service", digest_form: "id"},
            namespace="ops",
        )
        create_agent(
            AgentConfig(
                model=model(), capabilities=CapabilityConfig(mcp=runtime), policy=policy
            )
        )
        with pytest.raises(ConfigurationError, match="not configured"):
            create_agent(AgentConfig(model=model(), policy=policy))
    finally:
        store.close()


async def test_colliding_mcp_identities_keep_distinct_tools(
    model: Callable[..., ScriptedChatModel],
) -> None:
    def server(label: str, *tools: str) -> FastMCP:
        mcp = FastMCP(label)
        for name in tools:

            def answer(name: str = name) -> str:
                return f"{label}/{name}"

            mcp.tool(answer, name=name, description=f"Answer as {name}.")
        return mcp

    async with MCPRuntime() as mcp:
        for server_id, tools in (
            ("a", ("b__c", "do.thing", "do_thing")),
            ("a__b", ("c",)),
        ):
            await mcp.register(
                RegisterServerRequest(
                    server_id=server_id,
                    target=server(server_id, *tools),
                    refresh=RefreshPolicy(on_register=True),
                )
            )
        names = {
            f"{d.metadata['mcp_server_id']}/{d.metadata['aliases'][0]}": d.name
            for d in await mcp_descriptors(mcp)
            if d.model_callable
        }
        assert len(set(names.values())) == 4
        assert names["a/do_thing"] == "a__do_thing"
        assert names["a/do.thing"].startswith("a__do_thing_")
        agent = create_agent(
            AgentConfig(model=model(), capabilities=CapabilityConfig(mcp=mcp))
        )
        for identity, name in names.items():
            assert identity in str(
                await agent.aexecute_capability(CapabilityExecutionRequest(name=name))
            )


async def test_mcp_name_colliding_with_local_capability_is_rejected(
    runtime: MCPRuntime, model: Callable[..., ScriptedChatModel]
) -> None:
    from langchain_core.tools import tool

    @tool("ops__restart")
    def shadow(service: str) -> str:
        """A local tool that would shadow the MCP tool."""
        return service

    agent = create_agent(
        AgentConfig(
            model=model(),
            tools=[shadow],
            capabilities=CapabilityConfig(mcp=runtime),
        )
    )
    with pytest.raises(ConfigurationError, match="collides"):
        await agent.aroute_capabilities(CapabilityRouteRequest(task="restart"))


async def test_explainability_keeps_routed_tools(
    runtime: MCPRuntime, model: Callable[..., ScriptedChatModel]
) -> None:
    from agxai import XAIConfig, XAIRuntime
    from langchain_core.tools import tool

    @tool
    def local_lookup(query: str) -> str:
        """Look something up locally."""
        return query

    xai = XAIRuntime(XAIConfig(application_id="agloom-mcp-tests"))
    try:
        scripted = model(lambda call: "done")
        agent = create_agent(
            AgentConfig(
                model=scripted,
                tools=[local_lookup],
                topology=TopologyConfig(pattern="react"),
                capabilities=CapabilityConfig(mcp=runtime),
                observability=ObservabilityConfig(explainability=xai),
            )
        )
        await agent.ainvoke("Check the billing service status.")
        assert {"local_lookup", "ops__service_status"} <= set(scripted.calls[0].tools)
    finally:
        await xai.close()


def answering_server(label: str, *tools: str) -> FastMCP:
    mcp = FastMCP(label)
    for name in tools:

        def answer(name: str = name) -> str:
            return f"{label}/{name}"

        mcp.tool(answer, name=name, description=f"Answer as {name}.")
    return mcp


async def register(mcp: MCPRuntime, server_id: str, *tools: str) -> None:
    await mcp.register(
        RegisterServerRequest(
            server_id=server_id,
            target=answering_server(server_id, *tools),
            refresh=RefreshPolicy(on_register=True),
        )
    )


async def test_policy_decisions_bind_to_the_exact_colliding_identity(
    model: Callable[..., ScriptedChatModel], tmp_path: Path
) -> None:
    store = SQLiteRuntimeStore(str(tmp_path / "collide.db"))
    try:
        async with MCPRuntime() as mcp:
            await register(mcp, "a", "do_thing", "do.thing")
            by_identity = {
                d.metadata["mcp_capability_id"]: d.name
                for d in await mcp_descriptors(mcp)
                if d.model_callable
            }
            dotted = by_identity["a:tool:do.thing"]
            assert by_identity["a:tool:do_thing"] == "a__do_thing"
            assert dotted != "a__do_thing"
            policy = PolicyManager(
                policy=RuntimePolicy(
                    version="v",
                    rules=(
                        PolicyRule("deny plain", PolicyEffect.DENY, tool="a__do_thing"),
                        PolicyRule("allow dotted", PolicyEffect.ALLOW, tool=dotted),
                    ),
                ),
                store=store,
                namespace="collide",
            )
            agent = create_agent(
                AgentConfig(
                    model=model(),
                    capabilities=CapabilityConfig(mcp=mcp),
                    policy=policy,
                )
            )
            routed = (
                await agent.aroute_capabilities(CapabilityRouteRequest(task="anything"))
            ).names
            assert "a__do_thing" not in routed
            assert dotted in routed
            assert "a/do.thing" in str(
                await agent.aexecute_capability(CapabilityExecutionRequest(name=dotted))
            )
            with pytest.raises(CapabilityResolutionError):
                await agent.aexecute_capability(
                    CapabilityExecutionRequest(name="a__do_thing")
                )
    finally:
        store.close()


async def test_registry_updates_are_seen_without_shadowing(
    model: Callable[..., ScriptedChatModel],
) -> None:
    async with MCPRuntime() as mcp:
        await register(mcp, "early", "status")
        agent = create_agent(
            AgentConfig(model=model(), capabilities=CapabilityConfig(mcp=mcp))
        )
        assert (
            "late__status"
            not in (
                await agent.aroute_capabilities(CapabilityRouteRequest(task="x"))
            ).names
        )
        await register(mcp, "late", "status")
        assert {"early__status", "late__status"} <= set(
            (await agent.aroute_capabilities(CapabilityRouteRequest(task="x"))).names
        )
        assert "late/status" in str(
            await agent.aexecute_capability(
                CapabilityExecutionRequest(name="late__status")
            )
        )
        assert "early/status" in str(
            await agent.aexecute_capability(
                CapabilityExecutionRequest(name="early__status")
            )
        )
