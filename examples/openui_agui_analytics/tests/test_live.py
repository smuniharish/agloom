"""Live check against the model configured by EXPLABS_* (run with ``-m live``)."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from backend.app import chat_model, create_app
from fastapi.testclient import TestClient

from tests.test_app import finished, run, thread, user

pytestmark = pytest.mark.live


@pytest.fixture
def client() -> Iterator[TestClient]:
    if not os.getenv("EXPLABS_API_KEY"):
        pytest.skip("EXPLABS_API_KEY is not configured")
    with TestClient(create_app(chat_model)) as client:
        yield client


def test_live_run_streams_an_openui_program_over_ag_ui(client: TestClient) -> None:
    events = run(
        client, thread(client), [user("Plot 2025 monthly revenue for Cirrus.")]
    )
    end = finished(events)

    assert end["result"]["tool_results"] >= 1
    assert any(e["type"] == "TOOL_CALL_RESULT" for e in events)
    answer = end["result"]["answer"]
    assert "root = Card(" in answer
    assert "FollowUpBlock(" in answer
