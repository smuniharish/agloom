"""Use a local RetrievalLoom index for knowledge and for capability routing.

The application's knowledge collection remains available after the
capability router closes. No embeddings endpoint is needed.

Run:
    uv run python examples/49_retrieval_routing.py
"""

import asyncio

from _offline import DemoModel, ModelCall, call_tool
from langchain_core.messages import ToolMessage
from retrievalloom import (
    DocumentInput,
    EngineSetup,
    IngestionRequest,
    RetrievalEngine,
    RetrievalRequest,
    Scope,
    TextRepresentation,
)

from agloom import (
    AgentConfig,
    CapabilityConfig,
    CapabilityRouteRequest,
    ConfigurationError,
    RetrievalLoomCapabilityRouter,
    RetrievalLoomRouterConfig,
    TopologyConfig,
    create_agent,
)


async def main() -> None:
    scope = Scope(tenant_id="support-demo", collection="handbook")
    async with RetrievalEngine(EngineSetup()) as engine:
        await engine.ingest(
            IngestionRequest(
                scope=scope,
                documents=(
                    DocumentInput(
                        id="returns",
                        representations=(
                            TextRepresentation(
                                text="Standard returns are due in 30 days."
                            ),
                        ),
                    ),
                ),
            )
        )

        async def search_returns(query: str) -> str:
            """Search the handbook for returns policy and return deadlines."""
            result = await engine.retrieve(RetrievalRequest(query=query, scope=scope))
            assert result.evidence, "expected a handbook match"
            document = result.evidence[0].sources[0].document_id
            assert document == "returns"
            return result.evidence[0].display_text

        def order_status() -> str:
            """Look up the shipping and delivery status of an order."""
            return "In transit"

        def reply(call: ModelCall):
            latest = call.messages[-1]
            if isinstance(latest, ToolMessage):
                return latest.text
            assert call.tools == ("search_returns",)
            return call_tool("search_returns", query="standard returns")

        router = RetrievalLoomCapabilityRouter(
            RetrievalLoomRouterConfig(engine=engine, max_results=1)
        )
        try:
            agent = create_agent(
                AgentConfig(
                    model=DemoModel(reply=reply),
                    topology=TopologyConfig(pattern="react"),
                    tools=[search_returns, order_status],
                    capabilities=CapabilityConfig(router=router),
                )
            )
            request = "Search the returns policy for the standard returns deadline."
            answer = await agent.ainvoke(request)
            assert "30 days" in answer.text
            print(answer.text)
        finally:
            await router.aclose()

        try:
            await agent.aroute_capabilities(CapabilityRouteRequest(task=request))
        except ConfigurationError as error:
            rejected = str(error)
        else:
            raise AssertionError("a closed router must reject new requests")
        assert "closed" in rejected
        assert "30 days" in await search_returns("standard returns")


if __name__ == "__main__":
    asyncio.run(main())
