from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from backend.analytics import PRODUCTS, REGIONS, kpis, make_tools, revenue_by
from backend.studio import OPENUI_PROMPT, SYSTEM_PROMPT
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from tests.conftest import ScriptedModel, call

ANSWER = """root = Card([title, chart, followUps])
title = TextContent("EMEA revenue: $1.2M", "large-heavy")
chart = BarChart(["Atlas"], [Series("Revenue", [1200])])
followUps = FollowUpBlock([FollowUpItem("Compare with APAC")])"""


def thread(client: TestClient) -> str:
    response = client.post("/api/threads")
    assert response.status_code == 201
    return response.json()["threadId"]


def turn(
    client: TestClient, thread_id: str, content: str, **extra: Any
) -> list[dict[str, Any]]:
    with client.stream(
        "POST", f"/api/threads/{thread_id}/turns", json={"content": content, **extra}
    ) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        return [
            json.loads(line.removeprefix("data: "))
            for line in response.iter_lines()
            if line.startswith("data: ")
        ]


def test_breakdowns_reconcile_with_kpis() -> None:
    total = kpis()["revenue"]
    for dimension in ("region", "product", "month"):
        assert sum(r["revenue"] for r in revenue_by(dimension)) == total
    assert sum(kpis(region)["revenue"] for region in REGIONS) == total
    assert [r["product"] for r in revenue_by("product", region="EMEA")] == list(
        PRODUCTS
    )


def test_tools_validate_their_arguments() -> None:
    tools = {t.name: t for t in make_tools()}
    assert len(tools["top_customers"].invoke({"limit": 3, "region": "APAC"})) == 2
    with pytest.raises(ValidationError):
        tools["top_customers"].invoke({"limit": 50})
    with pytest.raises(ValidationError):
        tools["sales_kpis"].invoke({"region": "Mars"})


def test_system_prompt_is_the_generated_openui_prompt() -> None:
    assert SYSTEM_PROMPT.endswith(OPENUI_PROMPT)
    assert "openui-lang" in OPENUI_PROMPT
    assert "root = Card(" in OPENUI_PROMPT
    assert (
        "Query(" not in OPENUI_PROMPT
    )  # data comes from Agloom tools, not the browser


def test_turn_streams_tools_and_an_openui_answer_then_keeps_history(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    model = scripted(
        call("sales_kpis", "c1", region="EMEA"),
        AIMessage(content=ANSWER),
        AIMessage(content=ANSWER),
    )
    client = client_for(model)
    thread_id = thread(client)

    events = turn(client, thread_id, "How is EMEA doing?")
    types = [e["type"] for e in events]
    assert types[0] == "run_started"
    assert types[-1] == "run_finished"
    assert {"type": "topology", "topology": "react"} in events
    started = next(e for e in events if e["type"] == "tool_started")
    assert started["name"] == "sales_kpis"
    assert any(e["type"] == "tool_finished" and e["id"] == "c1" for e in events)
    assert events[-1]["answer"] == ANSWER
    assert events[-1]["toolCalls"] == 1
    tool_output = model.received[1][-1]
    assert json.loads(tool_output.text)["scope"] == "EMEA"
    assert model.received[0][0].text == SYSTEM_PROMPT

    events = turn(
        client,
        thread_id,
        "Compare with APAC",
        context={"compare": {"region": {"value": "APAC"}}},
    )
    assert events[-1]["type"] == "run_finished"
    task = model.received[-1][-1].text
    assert "Earlier conversation" in task
    assert ANSWER in task
    assert "Current request:\nCompare with APAC" in task
    assert '"APAC"' in task

    history = client.get(f"/api/threads/{thread_id}").json()["messages"]
    assert [m["role"] for m in history] == ["user", "assistant"] * 2
    assert history[1]["content"] == ANSWER


def test_failed_turn_reports_an_error_and_is_not_stored(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    client = client_for(scripted())
    thread_id = thread(client)

    events = turn(client, thread_id, "Revenue by month")

    assert events[-1]["type"] == "run_error"
    assert "execution_failed" in events[-1]["message"]
    assert client.get(f"/api/threads/{thread_id}").json()["messages"] == []


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"content": "   "}, 422),
        ({"content": "x" * 2_001}, 422),
        ({"content": "ok", "context": {"blob": "x" * 2_100}}, 422),
    ],
)
def test_invalid_turns_are_rejected_before_streaming(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
    body: dict[str, Any],
    status: int,
) -> None:
    client = client_for(scripted())
    response = client.post(f"/api/threads/{thread(client)}/turns", json=body)
    assert response.status_code == status


def test_unknown_threads_are_not_found(
    scripted: Callable[..., ScriptedModel],
    client_for: Callable[[ScriptedModel], TestClient],
) -> None:
    client = client_for(scripted())
    assert client.get("/api/threads/nope").status_code == 404
    assert (
        client.post("/api/threads/nope/turns", json={"content": "hi"}).status_code
        == 404
    )
