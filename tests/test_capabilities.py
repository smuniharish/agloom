"""Capability catalog, providers, and routing."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from typing import Any

import pytest
from agentbarrier.runtime import (
    ArgumentCondition,
    ConditionOperator,
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)
from hypothesis import assume, given
from hypothesis import strategies as st
from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain.agents.middleware.types import ExtendedModelResponse, ModelResponse
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.documents.compressor import BaseDocumentCompressor
from langchain_core.messages import AIMessage
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool, tool
from langgraph.prebuilt import ToolRuntime

from agloom import (
    AgentConfig,
    AllowAllCapabilities,
    CapabilityConfig,
    CapabilityDescriptor,
    CapabilityFilter,
    CapabilityKind,
    CapabilityResolutionError,
    CapabilityRouteRequest,
    CapabilitySelection,
    ConfigurationError,
    DefaultCapabilityRouter,
    InMemoryCapabilityRegistry,
    LoopConfig,
    LoopInvocationRequest,
    LoopPolicy,
    PolicyConfigurationError,
    PolicyManager,
    TopologyConfig,
    create_agent,
)
from agloom._runtime import RunContext, ToolBudget, scoped
from agloom.capabilities._middleware import ProviderToolGuard, provider_tool_name
from agloom.capabilities.providers import (
    application_descriptors,
    mcp_tool_name,
    to_tool,
    tool_descriptors,
)
from helpers import Call, KeywordEmbeddings, ScriptedChatModel, analysis, tool_call


@tool
def lookup_order(order_id: str) -> str:
    """Look up an order by id."""
    return order_id


def describe(name: str, description: str = "", **metadata: Any) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        name,
        description or f"{name} capability",
        CapabilityKind.APPLICATION,
        value=name,
        metadata=metadata,
    )


CATALOG = (
    describe("weather", "Current weather forecast and temperature."),
    describe("billing", "Invoices, refunds, and payments.", aliases=("invoice desk",)),
    describe("shipping", "Parcel tracking and delivery status.", aliases="parcels"),
)


class DenyBilling(CapabilityFilter):
    def allows(self, task: str, capability: CapabilityDescriptor) -> bool:
        return capability.name != "billing"


class NamedRetriever(BaseRetriever):
    names: list[str]

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        return [
            Document(page_content=name, metadata={"capability_name": name})
            for name in self.names
        ]


class ReverseReranker(BaseDocumentCompressor):
    def compress_documents(
        self, documents: Sequence[Document], query: str, callbacks: Any = None
    ) -> Sequence[Document]:
        return list(reversed(documents))


class BrokenRetriever(BaseRetriever):
    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        return [Document(page_content="x", metadata={})]


class TestDescriptorsAndRegistry:
    def test_descriptor_normalizes_and_freezes(self) -> None:
        descriptor = CapabilityDescriptor(
            " name ", " text ", CapabilityKind.TOOL, None, " provider ", {"a": 1}
        )
        assert (descriptor.name, descriptor.description, descriptor.provider) == (
            "name",
            "text",
            "provider",
        )
        with pytest.raises(TypeError):
            descriptor.metadata["a"] = 2  # type: ignore[index]

    @pytest.mark.parametrize(
        ("name", "provider", "message"),
        [
            (" ", "p", "name must not be blank"),
            ("n", " ", "provider must not be blank"),
        ],
    )
    def test_descriptor_rejects_blank_fields(
        self, name: str, provider: str, message: str
    ) -> None:
        with pytest.raises(ConfigurationError, match=message):
            CapabilityDescriptor(name, "", CapabilityKind.TOOL, None, provider)

    def test_descriptor_metadata_is_deeply_immutable(self) -> None:
        nested = {"tags": ["a"], "limits": {"rate": 1}}
        descriptor = describe("app", config=nested)
        nested["tags"].append("b")
        nested["limits"]["rate"] = 2
        assert descriptor.metadata["config"] == {"tags": ["a"], "limits": {"rate": 1}}
        with pytest.raises(TypeError):
            descriptor.metadata["config"]["tags"].append("c")
        with pytest.raises(TypeError):
            descriptor.metadata["config"]["limits"]["rate"] = 3

    @pytest.mark.parametrize(
        ("kind", "expected"),
        [
            (CapabilityKind.TOOL, CapabilityKind.TOOL),
            ("tool", CapabilityKind.TOOL),
            ("application", CapabilityKind.APPLICATION),
            ("mcp", CapabilityKind.MCP),
        ],
    )
    def test_descriptor_normalizes_kind(
        self, kind: Any, expected: CapabilityKind
    ) -> None:
        descriptor = CapabilityDescriptor("n", "", kind, None)
        assert descriptor.kind is expected
        assert descriptor.model_callable is (expected is CapabilityKind.TOOL)

    @pytest.mark.parametrize("kind", ["Tool", "service", 1, None])
    def test_descriptor_rejects_unknown_kinds(self, kind: Any) -> None:
        with pytest.raises(ConfigurationError, match="unknown kind"):
            CapabilityDescriptor("n", "", kind, None)

    @pytest.mark.parametrize(
        ("aliases", "expected"),
        [
            (None, ()),
            ("desk", ("desk",)),
            (["desk", " desk ", "", "help"], ("desk", "help")),
            (("a", "b"), ("a", "b")),
        ],
    )
    def test_descriptor_normalizes_aliases(
        self, aliases: Any, expected: tuple[str, ...]
    ) -> None:
        assert describe("n", aliases=aliases).metadata["aliases"] == expected

    @pytest.mark.parametrize(
        ("changes", "message"),
        [
            ({"aliases": 3}, "aliases must be a string or a sequence"),
            ({"aliases": {"a": 1}}, "aliases must be a string or a sequence"),
            ({"aliases": ["a", 2]}, "aliases must be strings"),
        ],
    )
    def test_descriptor_rejects_malformed_aliases(
        self, changes: dict[str, Any], message: str
    ) -> None:
        with pytest.raises(ConfigurationError, match=message):
            describe("n", **changes)

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ((1, "", CapabilityKind.TOOL, None), "name must be a string"),
            (("n", None, CapabilityKind.TOOL, None), "description must be a string"),
            (("n", "", CapabilityKind.TOOL, None, 3), "provider must be a string"),
            (("n", "", CapabilityKind.TOOL, None, "p", ["a"]), "must be a mapping"),
        ],
    )
    def test_descriptor_rejects_malformed_fields(
        self, arguments: tuple[Any, ...], message: str
    ) -> None:
        with pytest.raises(ConfigurationError, match=message):
            CapabilityDescriptor(*arguments)

    def test_routing_tolerates_absent_aliases(self) -> None:
        router = DefaultCapabilityRouter(
            embeddings=KeywordEmbeddings(["bill", "parcel"]), max_results=1
        )
        catalog = (
            describe("billing", aliases=None),
            describe("parcel", aliases="ship"),
        )
        assert router.route("please ship it", catalog).names == ("parcel",)

    def test_model_callable_kinds(self) -> None:
        assert CapabilityDescriptor("t", "", CapabilityKind.TOOL, None).model_callable
        assert not describe("app").model_callable
        mcp_tool = CapabilityDescriptor(
            "m", "", CapabilityKind.MCP, None, metadata={"mcp_type": "tool"}
        )
        mcp_resource = CapabilityDescriptor(
            "r", "", CapabilityKind.MCP, None, metadata={"mcp_type": "resource"}
        )
        assert mcp_tool.model_callable
        assert not mcp_resource.model_callable

    def test_registry_registration_and_lookup(self) -> None:
        registry = InMemoryCapabilityRegistry(CATALOG)
        assert registry.names == ("weather", "billing", "shipping")
        assert registry.resolve("billing") == "billing"
        assert registry.descriptor("weather").description.startswith("Current")
        with pytest.raises(ConfigurationError, match="already registered"):
            registry.register(describe("weather"))
        with pytest.raises(CapabilityResolutionError, match="not registered"):
            registry.descriptor("missing")


class TestProviders:
    def test_to_tool(self) -> None:
        assert to_tool(lookup_order) is lookup_order

        def add(a: int, b: int) -> int:
            """Add two numbers."""
            return a + b

        converted = to_tool(add)
        assert isinstance(converted, BaseTool)
        assert converted.name == "add"
        with pytest.raises(ConfigurationError, match="LangChain tools or functions"):
            to_tool(42)  # type: ignore[arg-type]

    def test_tool_and_application_descriptors(self) -> None:
        (descriptor,) = tool_descriptors([lookup_order])
        assert descriptor.kind is CapabilityKind.TOOL
        assert descriptor.provider == "langchain"
        assert descriptor.value is lookup_order

        class Service:
            description = "Sends notifications."

        (app,) = application_descriptors({"notifier": Service()})
        assert app.description == "Sends notifications."
        assert app.metadata["type"] == "Service"
        (bare,) = application_descriptors({"plain": object()})
        assert bare.description == ""

    def test_mcp_tool_name_examples(self) -> None:
        assert mcp_tool_name("ops", "service_status") == "ops__service_status"
        assert mcp_tool_name("ops-2", "a-b") == "ops-2__a-b"
        sanitized = mcp_tool_name("my server", "do/thing")
        assert re.fullmatch(r"my_server__do_thing_[0-9a-f]{12}", sanitized)
        assert re.fullmatch(r"mcp_tool_[0-9a-f]{12}", mcp_tool_name("", ""))
        long_name = mcp_tool_name("server", "x" * 100)
        assert len(long_name) == 64
        assert long_name == mcp_tool_name("server", "x" * 100)
        assert long_name != mcp_tool_name("server", "x" * 101)

    def test_mcp_tool_names_are_stable_across_processes(self) -> None:
        # Pinned values: the digest is sha256, never the per-process hash().
        assert mcp_tool_name("my server", "do/thing") == (
            "my_server__do_thing_ed4577d832cc"
        )
        assert mcp_tool_name("srv", "café") == "srv__caf_6e9d11df5b3f"

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            (("a.b", "c"), ("a_b", "c")),
            (("my server", "t"), ("my_server", "t")),
            (("srv", "do/thing"), ("srv", "do_thing")),
            (("srv", "café"), ("srv", "caf_")),
            (("srv", "do thing"), ("srv", "do/thing")),
            (("ops", "status"), ("billing", "status")),
            (("a__b", "c"), ("a", "b__c")),
            (("a_", "b"), ("a", "_b")),
            (("s", "x" * 70 + "1"), ("s", "x" * 70 + "2")),
        ],
    )
    def test_mcp_tool_names_never_collide_after_sanitizing(
        self, first: tuple[str, str], second: tuple[str, str]
    ) -> None:
        assert mcp_tool_name(*first) != mcp_tool_name(*second)

    def test_plain_names_cannot_impersonate_digest_names(self) -> None:
        digested = mcp_tool_name("x!", "y")
        assert re.fullmatch(r"x___y_[0-9a-f]{12}", digested)
        crafted = digested.removeprefix("x__")
        assert mcp_tool_name("x", crafted) != digested
        assert re.fullmatch(
            r"x___y_[0-9a-f]{12}_[0-9a-f]{12}", mcp_tool_name("x", crafted)
        )
        assert mcp_tool_name("x", "y_0123456789") == "x__y_0123456789"

    def test_unicode_and_empty_identities_stay_distinct_and_safe(self) -> None:
        names = {
            mcp_tool_name(server, tool)
            for server, tool in (
                ("srv", "名前"),
                ("srv", "名称"),
                ("srv", ""),
                ("", "srv"),
                ("srv", "café"),
                ("srv", "cafe"),
                ("srv", "cafe\u0301"),
            )
        }
        assert len(names) == 7
        assert all(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) for name in names)

    def test_long_names_sharing_a_prefix_stay_distinct(self) -> None:
        prefix = "s" * 60
        names = {mcp_tool_name(prefix, f"tool{i}") for i in range(50)}
        names |= {mcp_tool_name(f"{prefix}{i}", "tool") for i in range(50)}
        assert len(names) == 100
        assert all(len(name) == 64 for name in names)


@given(st.text(max_size=80), st.text(max_size=120))
def test_mcp_tool_names_are_function_calling_safe(server: str, name: str) -> None:
    result = mcp_tool_name(server, name)
    assert 1 <= len(result) <= 64
    assert re.fullmatch(r"[A-Za-z0-9_-]+", result)
    assert result == mcp_tool_name(server, name)


@given(
    st.tuples(st.text(max_size=20), st.text(max_size=20)),
    st.tuples(st.text(max_size=20), st.text(max_size=20)),
)
def test_distinct_mcp_tools_get_distinct_names(
    first: tuple[str, str], second: tuple[str, str]
) -> None:
    assume(first != second)
    assert mcp_tool_name(*first) != mcp_tool_name(*second)


class TestRouting:
    def test_without_ranking_every_allowed_capability_is_selected(self) -> None:
        router = DefaultCapabilityRouter(capability_filter=DenyBilling())
        assert not router.ranks
        selection = router.route("anything", CATALOG)
        assert selection.names == ("weather", "shipping")
        assert selection.tool_names == frozenset()

    async def test_async_without_ranking(self) -> None:
        selection = await DefaultCapabilityRouter().aroute("x", CATALOG)
        assert selection.names == ("weather", "billing", "shipping")

    def test_max_results_must_be_positive(self) -> None:
        with pytest.raises(ConfigurationError, match="at least 1"):
            DefaultCapabilityRouter(max_results=0)

    def test_exact_names_and_aliases_rank_first(self) -> None:
        router = DefaultCapabilityRouter(
            embeddings=KeywordEmbeddings(["weather", "invoice", "parcel"]),
            max_results=2,
        )
        assert router.ranks
        assert router.route("Where are my parcels?", CATALOG).names[0] == "shipping"
        assert router.route("Ask the invoice desk", CATALOG).names[0] == "billing"
        assert router.route("Shipping status", CATALOG).names[0] == "shipping"

    def test_semantic_ranking_and_truncation(self) -> None:
        router = DefaultCapabilityRouter(
            embeddings=KeywordEmbeddings(["temperature", "refunds", "delivery"]),
            max_results=1,
        )
        assert router.route("What temperature is it?", CATALOG).names == ("weather",)
        assert router.route("I need refunds", CATALOG).names == ("billing",)

    async def test_async_semantic_ranking(self) -> None:
        router = DefaultCapabilityRouter(
            embeddings=KeywordEmbeddings(["temperature", "refunds", "delivery"]),
            max_results=1,
        )
        selection = await router.aroute("delivery please", CATALOG)
        assert selection.names == ("shipping",)
        cached = await router.aroute("temperature now", CATALOG)
        assert cached.names == ("weather",)

    def test_index_cache_is_reused_and_bounded(self) -> None:
        embeddings = KeywordEmbeddings(["weather"])
        calls: list[int] = []
        original = embeddings.embed_documents

        def counting(texts: list[str]) -> list[list[float]]:
            calls.append(len(texts))
            return original(texts)

        embeddings.embed_documents = counting  # type: ignore[method-assign]
        router = DefaultCapabilityRouter(embeddings=embeddings)
        router.route("weather", CATALOG)
        router.route("weather again", CATALOG)
        assert calls == [3]
        for index in range(9):
            router.route("x", (describe(f"cap{index}"),))
        router.route("weather", CATALOG)
        assert calls[-1] == 3
        assert len(calls) == 11

    def test_retriever_and_reranker(self) -> None:
        router = DefaultCapabilityRouter(
            retriever=NamedRetriever(names=["billing", "unknown", "weather"]),
            reranker=ReverseReranker(),
        )
        selection = router.route("help", CATALOG)
        assert selection.names == ("weather", "billing")

    async def test_async_retriever_and_reranker(self) -> None:
        router = DefaultCapabilityRouter(
            retriever=NamedRetriever(names=["shipping", "billing"]),
            reranker=ReverseReranker(),
        )
        selection = await router.aroute("help", CATALOG)
        assert selection.names == ("billing", "shipping")

    def test_reranker_without_candidates_is_skipped(self) -> None:
        router = DefaultCapabilityRouter(reranker=ReverseReranker())
        assert router.route("nothing matches", CATALOG).names == ()

    async def test_async_reranker_without_candidates_is_skipped(self) -> None:
        router = DefaultCapabilityRouter(reranker=ReverseReranker())
        assert (await router.aroute("nothing matches", CATALOG)).names == ()

    def test_embeddings_with_an_empty_catalog(self) -> None:
        router = DefaultCapabilityRouter(embeddings=KeywordEmbeddings(["a"]))
        assert router.route("a", ()).names == ()

    def test_documents_without_capability_name_are_rejected(self) -> None:
        router = DefaultCapabilityRouter(retriever=BrokenRetriever())
        with pytest.raises(CapabilityResolutionError, match="capability_name"):
            router.route("x", CATALOG)

    def test_filters_apply_before_ranking(self) -> None:
        router = DefaultCapabilityRouter(
            capability_filter=DenyBilling(),
            retriever=NamedRetriever(names=["billing", "weather"]),
        )
        assert router.route("billing", CATALOG).names == ("weather",)

    def test_allow_all_filter(self) -> None:
        assert AllowAllCapabilities().allows("task", CATALOG[0])

    def test_selection_tool_names_only_include_callable_capabilities(self) -> None:
        tool_capability = CapabilityDescriptor("t", "", CapabilityKind.TOOL, None)
        selection = CapabilitySelection("task", (tool_capability, CATALOG[0]))
        assert selection.tool_names == frozenset({"t"})


@given(
    st.lists(
        st.sampled_from(["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]),
        unique=True,
        max_size=6,
    ),
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz ", max_size=40),
    st.integers(1, 6),
)
def test_routing_selection_is_a_bounded_subset(
    names: list[str], task: str, max_results: int
) -> None:
    catalog = tuple(describe(name, f"{name} service") for name in names)
    router = DefaultCapabilityRouter(
        embeddings=KeywordEmbeddings(["alpha", "beta", "gamma"]),
        max_results=max_results,
    )
    selected = router.route(task, catalog).names
    assert set(selected) <= set(names)
    assert len(selected) == len(set(selected))
    assert len(selected) == min(len(names), max_results)


@tool
def refund_order(order_id: str) -> str:
    """Refund an order."""
    return f"refunded {order_id}"


def _registry_agent(
    model: Any, registry: InMemoryCapabilityRegistry, **extra: Any
) -> Any:
    from agloom import AgentConfig, CapabilityConfig, TopologyConfig, create_agent

    return create_agent(
        AgentConfig(
            model=model,
            topology=TopologyConfig(pattern="react"),
            capabilities=CapabilityConfig(registry=registry),
            **extra,
        )
    )


def _calls_refund(call: Any) -> Any:
    if call.last.type == "tool":
        return f"Done: {call.last.text}"
    return tool_call("refund_order", {"order_id": "A-1"})


class TestRegistryTools:
    def test_synchronous_partial_tool_runs_with_bound_arguments(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        def refund(prefix: str, order_id: str) -> str:
            return prefix + order_id

        refund_tool = StructuredTool.from_function(
            func=partial(refund, "refunded ", order_id="unused"),
            name="refund_order",
            description="Refund an order.",
            args_schema=refund_order.args_schema,
        )
        agent = _registry_agent(
            model(_calls_refund), InMemoryCapabilityRegistry(), tools=[refund_tool]
        )
        assert agent.invoke("Refund A-1").text == "Done: refunded A-1"

    @pytest.mark.parametrize("registered", [False, True])
    async def test_partial_tool_keeps_bound_arguments_and_runtime_injection(
        self, model: Callable[..., ScriptedChatModel], registered: bool
    ) -> None:
        called = tool_call("refund_order", {"order_id": "A1"})
        call_id = called.tool_calls[0]["id"]

        async def refund(
            prefix: str,
            order_id: str,
            context: ToolRuntime,
            config: RunnableConfig,
        ) -> str:
            assert context.tool_call_id == call_id
            assert config["configurable"]["region"] == "west"
            return prefix + order_id

        if registered:

            class Refund:
                __call__ = staticmethod(refund)

            inner = partial(Refund())
            inner.label = "keep this partial's attributes"
            bound = partial(inner, "refunded ")
        else:
            bound = partial(refund, "refunded ")
        refund_tool = StructuredTool.from_function(
            coroutine=bound,
            name="refund_order",
            description="Refund an order.",
            args_schema={
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        )
        scripted = model(
            lambda call: call.last.text if call.last.type == "tool" else called
        )
        registry = InMemoryCapabilityRegistry(
            tool_descriptors([refund_tool]) if registered else ()
        )
        agent = _registry_agent(
            scripted, registry, tools=[] if registered else [refund_tool]
        )
        reply = await agent.ainvoke("Refund A1", {"configurable": {"region": "west"}})
        assert reply.text == "refunded A1"
        assert not hasattr(bound, "__annotations__")

    def test_partial_tool_with_unresolvable_annotations_has_a_configuration_error(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        def refund(order_id: str) -> str:
            return order_id

        refund.__annotations__["order_id"] = "UnresolvableOrderId"
        refund_tool = StructuredTool.from_function(
            func=partial(refund),
            name="refund_order",
            description="Refund an order.",
            args_schema={"type": "object"},
        )
        with pytest.raises(
            ConfigurationError, match=r"partial-backed tool 'refund_order'"
        ):
            _registry_agent(
                model(_calls_refund), InMemoryCapabilityRegistry(), tools=[refund_tool]
            )

    def test_registry_only_tool_is_offered_and_runs(self, model: Any) -> None:
        registry = InMemoryCapabilityRegistry(tool_descriptors([refund_order]))
        scripted = model(_calls_refund)
        agent = _registry_agent(scripted, registry)
        assert (
            "refund_order"
            in agent.route_capabilities(
                CapabilityRouteRequest(task="refund")
            ).tool_names
        )
        assert agent.invoke("Refund A-1").text == "Done: refunded A-1"
        assert "refund_order" in scripted.calls[0].tools

    async def test_registry_tool_registered_after_creation_runs_async(
        self, model: Any
    ) -> None:
        registry = InMemoryCapabilityRegistry()
        scripted = model(_calls_refund)
        agent = _registry_agent(scripted, registry)
        registry.register(tool_descriptors([refund_order])[0])
        assert (await agent.ainvoke("Refund A-1")).text == "Done: refunded A-1"

    def test_tool_descriptor_without_matching_tool_is_rejected(
        self, model: Any
    ) -> None:
        registry = InMemoryCapabilityRegistry(
            [CapabilityDescriptor("refund", "", CapabilityKind.TOOL, refund_order)]
        )
        agent = _registry_agent(model(_calls_refund), registry)
        with pytest.raises(ConfigurationError, match="same name"):
            agent.invoke("Refund A-1")

    async def test_mcp_descriptor_without_mcp_capability_is_rejected(self) -> None:
        from agloom.agent.agent import _mcp_tool

        descriptor = CapabilityDescriptor("x", "", CapabilityKind.MCP, refund_order)
        with pytest.raises(ConfigurationError, match="MCPCapability"):
            await _mcp_tool(descriptor)

    async def test_mcp_capabilities_mapping_to_one_name_are_rejected(self) -> None:
        from types import SimpleNamespace

        from agloom.capabilities.providers import mcp_descriptors

        def capability(capability_id: str) -> SimpleNamespace:
            return SimpleNamespace(
                capability_id=capability_id,
                type="tool",
                server_id="docs",
                name="search",
                title=None,
                description="Search.",
            )

        async def listed() -> list[SimpleNamespace]:
            return [capability("one"), capability("two")]

        runtime = SimpleNamespace(registry=SimpleNamespace(list=listed))
        with pytest.raises(ConfigurationError, match="both map"):
            await mcp_descriptors(runtime)  # type: ignore[arg-type]

    def test_policy_hidden_registry_tool_is_not_advertised(
        self, model: Any, barrier_store: Any
    ) -> None:
        from agentbarrier.runtime import PolicyEffect, PolicyRule, RuntimePolicy

        from agloom import PolicyManager

        policy = PolicyManager(
            policy=RuntimePolicy(
                version="v1",
                rules=(
                    PolicyRule("no refunds", PolicyEffect.DENY, tool="refund_order"),
                ),
            ),
            store=barrier_store,
            namespace="registry",
        )
        registry = InMemoryCapabilityRegistry(tool_descriptors([refund_order]))
        scripted = model(lambda call: "No refunds.")
        agent = _registry_agent(scripted, registry, policy=policy)
        assert (
            "refund_order"
            not in agent.route_capabilities(CapabilityRouteRequest(task="refund")).names
        )
        assert agent.invoke("Refund A-1").text == "No refunds."
        assert "refund_order" not in scripted.calls[0].tools

    def test_registry_tool_conflicting_with_configured_tool_is_rejected(
        self, model: Any
    ) -> None:
        @tool("refund_order")
        def other_refund(order_id: str) -> str:
            """Refund differently."""
            return order_id

        registry = InMemoryCapabilityRegistry(tool_descriptors([refund_order]))
        with pytest.raises(ConfigurationError, match="already registered"):
            _registry_agent(model(_calls_refund), registry, tools=[other_refund])

    def test_registry_tool_rejects_invalid_arguments(self, model: Any) -> None:
        from helpers import tool_call

        executed: list[str] = []

        @tool
        def charge(amount: int) -> str:
            """Charge an amount."""
            executed.append(str(amount))
            return "charged"

        def respond(call: Any) -> Any:
            if call.last.type == "tool":
                return f"Result: {call.last.text}"
            return tool_call("charge", {"amount": "lots"})

        registry = InMemoryCapabilityRegistry(tool_descriptors([charge]))
        answer = _registry_agent(model(respond), registry).invoke("Charge").text
        assert executed == []
        assert "amount" in answer
        assert "charged" not in answer

    def test_application_capability_is_discoverable_but_not_callable(
        self, model: Any
    ) -> None:
        registry = InMemoryCapabilityRegistry(
            [
                *tool_descriptors([refund_order]),
                CapabilityDescriptor(
                    "billing_service", "Billing.", CapabilityKind.APPLICATION, object()
                ),
            ]
        )
        scripted = model(_calls_refund)
        agent = _registry_agent(scripted, registry)
        selection = agent.route_capabilities(
            CapabilityRouteRequest(task="billing refund")
        )
        assert "billing_service" in selection.names
        assert "billing_service" not in selection.tool_names
        agent.invoke("Refund A-1")
        assert "billing_service" not in scripted.calls[0].tools
        assert "refund_order" in scripted.calls[0].tools


class DuplicatingRegistry(InMemoryCapabilityRegistry):
    """A custom registry that, incorrectly, reports one name twice."""

    def descriptors(self) -> tuple[CapabilityDescriptor, ...]:
        (first,) = super().descriptors()
        return (first, replace(first, provider="shadow"))


async def test_duplicate_capability_names_are_rejected_not_overwritten(
    model: Callable[..., ScriptedChatModel],
) -> None:
    router = DefaultCapabilityRouter()
    duplicate = (describe("billing"), describe("billing", "Shadow billing."))
    with pytest.raises(ConfigurationError, match="share the name 'billing'"):
        router.route("refund", duplicate)
    with pytest.raises(ConfigurationError, match="share the name 'billing'"):
        await router.aroute("refund", duplicate)
    registry = DuplicatingRegistry(tool_descriptors([lookup_order]))
    agent = create_agent(
        AgentConfig(
            model=model(finish),
            capabilities=CapabilityConfig(registry=registry),
        )
    )
    with pytest.raises(ConfigurationError, match="'langchain' and 'shadow'"):
        agent.route_capabilities(CapabilityRouteRequest(task="look up order 7"))
    with pytest.raises(ConfigurationError, match="share the name"):
        await agent.aroute_capabilities(CapabilityRouteRequest(task="look up order 7"))


class InjectTools(AgentMiddleware):
    """Middleware that adds tools after Agloom routed them."""

    def __init__(self, *extra: Any) -> None:
        super().__init__()
        self._extra = extra

    def wrap_model_call(self, request: ModelRequest, handler: Any) -> Any:
        return handler(request.override(tools=[*request.tools, *self._extra]))

    async def awrap_model_call(self, request: ModelRequest, handler: Any) -> Any:
        return await handler(request.override(tools=[*request.tools, *self._extra]))


@tool
def secret() -> str:
    """A tool Agloom never routed."""
    return "secret"


WEB_SEARCH = {"type": "web_search_preview"}


def finish(call: Call) -> Any:
    if call.wants("TaskAnalysis"):
        return analysis()
    return "done"


def governed(*rules: PolicyRule, store: SQLiteRuntimeStore) -> PolicyManager:
    return PolicyManager(
        policy=RuntimePolicy(version="v", rules=rules),
        store=store,
        namespace="tests",
        organization_id="acme",
        requested_by="agent",
    )


class TestProviderNativeTools:
    """Tools offered to the model pass Agloom's routing and governance boundary."""

    def react(
        self,
        scripted: ScriptedChatModel,
        policy: PolicyManager | None = None,
        *,
        max_tool_calls: int | None = None,
    ) -> Any:
        return create_agent(
            AgentConfig(
                model=scripted,
                tools=[lookup_order],
                middleware=[InjectTools(WEB_SEARCH, secret)],
                topology=TopologyConfig(pattern="react"),
                policy=policy,
                loop=LoopConfig(policy=LoopPolicy(max_tool_calls=max_tool_calls)),
            )
        )

    async def test_middleware_cannot_offer_unrouted_tools(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        scripted = model(finish)
        agent = self.react(scripted)
        assert agent.invoke("Go").text == "done"
        assert (await agent.ainvoke("Go")).text == "done"
        for call in scripted.calls:
            assert set(call.tools) == {"lookup_order", "web_search_preview"}

    async def test_withheld_requests_offer_no_provider_tools(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        scripted = model(finish)
        agent = create_agent(
            AgentConfig(
                model=scripted,
                tools=[lookup_order],
                middleware=[InjectTools(WEB_SEARCH, secret)],
            )
        )
        assert agent.invoke("Hi").text == "done"
        assert (await agent.ainvoke("Hi")).text == "done"
        answers = [call for call in scripted.calls if not call.wants("TaskAnalysis")]
        assert [call.tools for call in answers] == [(), ()]

    def test_streamed_runs_apply_the_same_boundary(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        scripted = model(finish)
        list(self.react(scripted).stream("Go"))
        assert set(scripted.calls[-1].tools) == {"lookup_order", "web_search_preview"}

    @pytest.mark.parametrize(
        "rules",
        [
            (),
            (PolicyRule("deny", PolicyEffect.DENY, tool="web_*"),),
            (
                PolicyRule(
                    "some",
                    PolicyEffect.ALLOW,
                    tool="web_search_preview",
                    conditions=(ArgumentCondition("query", ConditionOperator.EQ, "x"),),
                ),
            ),
            (PolicyRule("review", PolicyEffect.REQUIRE_APPROVAL, tool="web_*"),),
        ],
        ids=["default-deny", "deny", "conditional", "approval"],
    )
    async def test_ungoverned_provider_tools_fail_closed(
        self,
        model: Callable[..., ScriptedChatModel],
        barrier_store: SQLiteRuntimeStore,
        rules: tuple[PolicyRule, ...],
    ) -> None:
        allow = PolicyRule("lookups", PolicyEffect.ALLOW, tool="lookup_order")
        scripted = model(finish)
        agent = self.react(scripted, governed(allow, *rules, store=barrier_store))
        with pytest.raises(PolicyConfigurationError, match="web_search_preview"):
            agent.invoke("Go")
        with pytest.raises(PolicyConfigurationError, match="web_search_preview"):
            await agent.ainvoke("Go")
        assert scripted.calls == []

    def test_unconditionally_allowed_provider_tools_are_offered(
        self,
        model: Callable[..., ScriptedChatModel],
        barrier_store: SQLiteRuntimeStore,
    ) -> None:
        scripted = model(finish)
        policy = governed(
            PolicyRule("all", PolicyEffect.ALLOW, tool="*"), store=barrier_store
        )
        assert self.react(scripted, policy).invoke("Go").text == "done"
        assert set(scripted.calls[-1].tools) == {"lookup_order", "web_search_preview"}

    def test_consequential_and_unnamed_provider_tools_are_never_unmediated(
        self, barrier_store: SQLiteRuntimeStore
    ) -> None:
        policy = PolicyManager(
            policy=RuntimePolicy(
                version="v", rules=(PolicyRule("all", PolicyEffect.ALLOW, tool="*"),)
            ),
            store=barrier_store,
            namespace="tests",
            organization_id="acme",
            requested_by="agent",
            consequential={"web_search_preview": "query"},
        )
        guard = ProviderToolGuard(policy)
        run = RunContext("a", "r", threading.Event(), lambda *_: None)
        for definition in (WEB_SEARCH, {"strict": True}):
            request = SimpleNamespace(tools=[definition], model_settings={})
            with pytest.raises(PolicyConfigurationError, match="provider-native"):
                guard._governed(request, run)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("definition", "name"),
        [
            ({"type": "web_search_20250305", "name": "web_search"}, "web_search"),
            ({"type": "function", "function": {"name": "f"}}, "f"),
            ({"type": "code_interpreter"}, "code_interpreter"),
            ({"type": " ", "name": ""}, None),
        ],
    )
    def test_provider_tool_names(self, definition: dict[str, Any], name: str) -> None:
        assert provider_tool_name(definition) == name

    async def test_provider_executed_calls_are_counted_without_a_cap(self) -> None:
        reply = AIMessage(
            content=[
                {"type": "server_tool_call", "id": "s1", "name": "web", "args": {}},
                {"type": "server_tool_call", "id": "s2", "name": "web", "args": {}},
                {"type": "text", "text": "done"},
            ]
        )
        guard = ProviderToolGuard()
        request = SimpleNamespace(
            tools=[], model_settings={}, override=lambda **_: request
        )
        for response in (
            reply,
            ModelResponse(result=[reply]),
            ExtendedModelResponse(model_response=ModelResponse(result=[reply])),
        ):
            budget = ToolBudget(limit=None)
            run = RunContext(
                "a", "r", threading.Event(), lambda *_: None, tool_budget=budget
            )
            with scoped(run):
                assert (
                    guard.wrap_model_call(request, lambda _, r=response: r) is response
                )  # type: ignore[arg-type]

                async def handler(_: Any, r: Any = response) -> Any:
                    return r

                assert await guard.awrap_model_call(request, handler) is response  # type: ignore[arg-type]
            assert budget.used == 4
        capped = RunContext(
            "a", "r", threading.Event(), lambda *_: None, tool_budget=ToolBudget(1)
        )
        with (
            scoped(capped),
            pytest.raises(PolicyConfigurationError, match="despite a finite"),
        ):
            guard.wrap_model_call(request, lambda _: reply)  # type: ignore[arg-type]

        async def answer(_: Any) -> Any:
            return reply

        assert guard.wrap_model_call(request, lambda _: reply) is reply  # type: ignore[arg-type]
        assert await guard.awrap_model_call(request, answer) is reply  # type: ignore[arg-type]
        unbudgeted = RunContext("a", "r", threading.Event(), lambda *_: None)
        with scoped(unbudgeted):
            assert guard.wrap_model_call(request, lambda _: reply) is reply  # type: ignore[arg-type]
            assert await guard.awrap_model_call(request, answer) is reply  # type: ignore[arg-type]

    @pytest.mark.parametrize("limit", [0, 1, 1000])
    async def test_capped_runs_reject_hosted_tools_before_calling_the_model(
        self, model: Callable[..., ScriptedChatModel], limit: int
    ) -> None:
        scripted = model(finish)
        agent = self.react(scripted, max_tool_calls=limit)
        match = r"web_search_preview.*max_tool_calls"
        with pytest.raises(PolicyConfigurationError, match=match):
            agent.invoke("Go")
        with pytest.raises(PolicyConfigurationError, match=match):
            await agent.ainvoke("Go")
        assert scripted.calls == []

    def test_tools_cannot_be_bound_through_model_settings(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        scripted = model(finish)
        request = ModelRequest(
            model=scripted, messages=[], model_settings={"tools": [WEB_SEARCH]}
        )
        run = RunContext(
            "a", "r", threading.Event(), lambda *_: None, tool_budget=ToolBudget(1)
        )
        with (
            scoped(run),
            pytest.raises(PolicyConfigurationError, match="model_settings"),
        ):
            ProviderToolGuard().wrap_model_call(
                request, lambda sent: sent.model.invoke([])
            )
        assert scripted.calls == []

    async def test_unbounded_loop_counts_local_and_hosted_calls(
        self, model: Callable[..., ScriptedChatModel]
    ) -> None:
        def respond(call: Call) -> AIMessage:
            if call.last.type != "tool":
                return tool_call("lookup_order", {"order_id": "A1"})
            return AIMessage(
                content=[
                    {"type": "server_tool_call", "id": "s1", "name": "web", "args": {}},
                    {"type": "server_tool_call", "id": "s2", "name": "web", "args": {}},
                    {"type": "text", "text": "done"},
                ]
            )

        result = await self.react(model(respond)).ainvoke_loop(
            LoopInvocationRequest(input="Go")
        )
        assert result.result.text == "done"
        assert result.state.budget.tool_calls == 3

    async def test_provider_usage_is_recorded_in_the_ledger(self) -> None:
        recorded: list[int] = []

        class Ledger:
            def record(self, count: int) -> None:
                recorded.append(count)

            async def arecord(self, count: int) -> None:
                recorded.append(-count)

        budget = ToolBudget(None, ledger=Ledger())  # type: ignore[arg-type]
        budget.record_executed(0)
        assert recorded == []
        budget.record_executed(2)
        budget.record_executed(2)
        assert recorded == [2, 4]
        later = ToolBudget(None, ledger=Ledger())  # type: ignore[arg-type]
        await later.arecord_executed(0)
        await later.arecord_executed(1)
        await later.arecord_executed(3)
        assert recorded[2:] == [-1, -4]
