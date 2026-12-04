"""Live check against the model configured by EXPLABS_* (run with ``-m live``)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from backend.app import chat_model, create_app
from fastapi.testclient import TestClient

from tests.test_app import finished, run, service, thread

pytestmark = pytest.mark.live
TASK = (
    "checkout-api in production has been failing since its latest deploy. "
    "Find the cause in its logs and roll it back if the deploy is to blame."
)


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    if not os.getenv("EXPLABS_API_KEY"):
        pytest.skip("EXPLABS_API_KEY is not configured")
    with TestClient(create_app(chat_model, state=tmp_path)) as client:
        yield client


def test_live_rollback_pauses_for_approval_then_completes(client: TestClient) -> None:
    thread_id = thread(client)
    events = run(client, thread_id, TASK)
    end = finished(events)

    assert end["outcome"]["type"] == "interrupt", end
    assert end["result"]["topology"] in {"react", "planner"}
    assert any(e["type"] == "TOOL_CALL_RESULT" for e in events)
    (interrupt,) = end["outcome"]["interrupts"]
    assert interrupt["metadata"]["tool"] == "rollback_service"
    assert interrupt["metadata"]["arguments"]["service"] == "checkout-api"
    assert service(client, "checkout-api")["version"] == "4.18.2"

    resume = [
        {
            "interruptId": interrupt["id"],
            "status": "resolved",
            "payload": {"approved": True},
        }
    ]
    events = run(client, thread_id, resume=resume)
    end = finished(events)

    assert end["outcome"]["type"] == "success", end
    assert end["result"]["answer"].strip()
    assert service(client, "checkout-api")["version"] == "4.18.1"
    assert all(s["replicas"] <= 12 for s in client.get("/api/state").json()["services"])
