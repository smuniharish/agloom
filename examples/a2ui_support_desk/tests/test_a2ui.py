"""The surface hub validates A2UI messages and serves reconnecting renderers."""

from __future__ import annotations

import pytest
from backend import views
from backend.a2ui import A2uiProtocolError, StreamCapacityError, SurfaceHub
from backend.orders import OrderBook


def test_rejects_unknown_components_and_dangling_children() -> None:
    hub = SurfaceHub()
    with pytest.raises(A2uiProtocolError):
        hub.create("s", [{"id": "root", "component": "Marquee"}], {})
    with pytest.raises(A2uiProtocolError):
        hub.create("s", [{"id": "root", "component": "Column", "children": ["x"]}], {})
    assert "s" not in hub


def test_rejects_missing_required_properties() -> None:
    hub = SurfaceHub()
    hub.create("s", [{"id": "root", "component": "Text", "text": "ok"}], {})
    with pytest.raises(A2uiProtocolError):
        hub.update_components("s", [{"id": "root", "component": "Button"}])
    assert hub.components("s")["root"]["component"] == "Text"


def test_snapshot_replays_current_state_to_new_subscribers() -> None:
    hub = SurfaceHub()
    hub.create(views.DESK, *views.desk_surface())
    hub.create(views.ORDERS, *views.orders_surface(OrderBook().orders()))
    hub.update_data(views.DESK, "/request", "Refund A-1005")
    hub.update_data(views.ORDERS, "/orders/A-1005/label", "Status: refunded")

    subscriber = hub.subscribe()
    first = subscriber.queue.get_nowait()
    second = subscriber.queue.get_nowait()

    assert first is not None
    assert second is not None
    assert first["createSurface"]["dataModel"]["request"] == "Refund A-1005"
    orders = second["createSurface"]["dataModel"]["orders"]
    assert orders["A-1005"]["label"] == "Status: refunded"
    assert orders["A-1001"]["status"] == "delivered"


def test_slow_subscriber_stops_receiving_but_holds_its_slot_until_disconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.a2ui.MAX_EVENT_STREAMS", 1)
    hub = SurfaceHub(subscriber_limit=2)
    hub.create("s", [{"id": "root", "component": "Text", "text": {"@path": "/t"}}], {})
    subscriber = hub.subscribe()
    for value in ("a", "b", "c"):
        hub.update_data("s", "/t", value)
    assert subscriber.closed
    hub.update_data("s", "/t", "d")
    assert subscriber.queue.qsize() == 2
    with pytest.raises(StreamCapacityError):
        hub.subscribe()
    hub.unsubscribe(subscriber)
    replacement = hub.subscribe()
    current = replacement.queue.get_nowait()
    assert current is not None
    assert current["createSurface"]["dataModel"] == {"t": "d"}


def test_stream_starting_after_session_eviction_gets_no_snapshot() -> None:
    hub = SurfaceHub()
    hub.create(views.DESK, *views.desk_surface())
    hub.close()

    subscriber = hub.subscribe()
    assert subscriber.closed
    assert subscriber.queue.empty()


def test_rejects_paths_that_are_not_json_pointers() -> None:
    hub = SurfaceHub()
    hub.create("s", [{"id": "root", "component": "Text", "text": "x"}], {})
    with pytest.raises(A2uiProtocolError):
        hub.update_data("s", "relative", 1)
