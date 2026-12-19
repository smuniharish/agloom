"""Serve an authenticated A2A agent and call it as another agent's tool.

This runs the official JSON-RPC HTTP routes and SDK client against a local
ASGI app, without opening a network listener. The one-time token identifies
the demo client; the application would supply its own identity provider.

Run:
    uv run python examples/51_a2a_round_trip.py
"""

import asyncio
import json
import os
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from tempfile import TemporaryDirectory

import httpx
from _offline import DemoModel, ModelCall, call_tool
from a2a.client import ClientConfig, create_client
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.types import AgentSkill
from agentbarrier.runtime import (
    PolicyEffect,
    PolicyRule,
    RuntimePolicy,
    SQLiteRuntimeStore,
)
from langchain_core.messages import ToolMessage
from starlette.applications import Starlette
from starlette.authentication import AuthCredentials, AuthenticationBackend, SimpleUser
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import HTTPConnection

from agloom import (
    A2AAgentCardConfig,
    A2AHandlerConfig,
    A2ASendMessageToolConfig,
    AgentConfig,
    PolicyManager,
    TopologyConfig,
    a2a_send_message_tool,
    create_a2a_agent_card,
    create_a2a_handler,
    create_agent,
)

BASE_URL = "http://review.example"
SUMMARY = "The release notes include a rollback plan."


class DemoAuth(AuthenticationBackend):
    def __init__(self, token: str) -> None:
        self.token = token

    async def authenticate(
        self, conn: HTTPConnection
    ) -> tuple[AuthCredentials, SimpleUser] | None:
        header = conn.headers.get("authorization", "")
        if compare_digest(header.encode(), f"Bearer {self.token}".encode()):
            return AuthCredentials(["a2a"]), SimpleUser("releases-service")
        return None


async def round_trip(store: SQLiteRuntimeStore) -> None:
    invoked: list[str] = []

    def review(call: ModelCall) -> str:
        request = call.messages[-1].text
        invoked.append(request)
        assert "rollback plan" in request
        return SUMMARY

    reviewer_policy = PolicyManager(
        policy=RuntimePolicy(version="review-v1", rules=()),
        store=store,
    )
    reviewer = create_agent(
        AgentConfig(
            model=DemoModel(reply=review),
            policy=reviewer_policy,
            topology=TopologyConfig(pattern="react"),
        )
    )
    card = create_a2a_agent_card(
        A2AAgentCardConfig(
            name="Release reviewer",
            description="Check the contents of a release note.",
            url=f"{BASE_URL}/a2a",
            version="1",
            skills=(
                AgentSkill(
                    id="review",
                    name="Review",
                    description="Review release notes",
                    tags=["releases"],
                ),
            ),
        )
    )
    token = token_urlsafe()
    handler = create_a2a_handler(
        A2AHandlerConfig(agent=reviewer, policy=reviewer_policy, agent_card=card)
    )
    app = Starlette(
        routes=[
            *create_agent_card_routes(card),
            *create_jsonrpc_routes(handler, "/a2a"),
        ],
        middleware=[Middleware(AuthenticationMiddleware, backend=DemoAuth(token))],
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=BASE_URL,
            headers={"Authorization": f"Bearer {token}"},
        ) as http:
            client = await create_client(
                BASE_URL, client_config=ClientConfig(httpx_client=http, streaming=True)
            )
            try:
                remote = a2a_send_message_tool(
                    A2ASendMessageToolConfig(client=client, name="review_release")
                )

                def reply(call: ModelCall):
                    latest = call.messages[-1]
                    if isinstance(latest, ToolMessage):
                        task = json.loads(latest.text)
                        assert task["status"]["state"] == "TASK_STATE_COMPLETED"
                        return task["artifacts"][0]["parts"][0]["text"]
                    return call_tool(
                        "review_release", text="Release note: includes a rollback plan."
                    )

                policy = PolicyManager(
                    policy=RuntimePolicy(
                        version="caller-v1",
                        rules=(
                            PolicyRule(
                                "allow reviewer", PolicyEffect.ALLOW, tool=remote.name
                            ),
                        ),
                    ),
                    store=store,
                )
                caller = create_agent(
                    AgentConfig(
                        model=DemoModel(reply=reply),
                        tools=[remote],
                        policy=policy,
                        topology=TopologyConfig(pattern="react"),
                    )
                )
                result = await caller.ainvoke("Ask the release reviewer.")
                assert result.text == SUMMARY
                assert invoked == ["Release note: includes a rollback plan."]
                print(result.text)
            finally:
                await client.close()
    finally:
        await handler.aclose()


async def main() -> None:
    os.environ.setdefault("OTEL_INSTRUMENTATION_A2A_SDK_ENABLED", "false")
    with (
        TemporaryDirectory() as directory,
        SQLiteRuntimeStore(Path(directory) / "policy.db") as store,
    ):
        await round_trip(store)


if __name__ == "__main__":
    asyncio.run(main())
