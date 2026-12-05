"""Live check against the model configured by EXPLABS_* (run with ``-m live``)."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from backend.analytics import kpis
from backend.app import chat_model, create_app
from fastapi.testclient import TestClient

from tests.test_app import thread, turn

pytestmark = pytest.mark.live


@pytest.fixture
def client() -> Iterator[TestClient]:
    if not os.getenv("EXPLABS_API_KEY"):
        pytest.skip("EXPLABS_API_KEY is not configured")
    with TestClient(create_app(chat_model)) as client:
        yield client


def test_live_answer_is_an_openui_program_built_from_tool_data(
    client: TestClient,
) -> None:
    events = turn(client, thread(client), "Show 2025 revenue for EMEA by product.")
    end = events[-1]

    assert end["type"] == "run_finished", end
    assert end["toolCalls"] >= 1
    assert any(e["type"] == "tool_started" for e in events)
    answer = end["answer"]
    assert "root = Card(" in answer
    assert "FollowUpBlock(" in answer
    assert kpis("EMEA")["revenue"] > 0
