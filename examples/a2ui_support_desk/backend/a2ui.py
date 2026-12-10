"""A2UI v1.0 surfaces of one browser session, validated before they are sent.

Every agent-to-renderer message is first applied to an `a2ui-core`
`MessageProcessor`, the reference implementation of the protocol, with strict
validation, so an unknown component, a missing required property, or a dangling
child reference fails on the server instead of in the browser. Components that
an update leaves unreachable from the root are allowed; renderers do not show
them. The hub keeps the current components and data model of each
surface so a reconnecting renderer receives one `createSurface` per surface.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from a2ui.core.basic_catalog.v1_0 import BasicCatalog
from a2ui.core.processing.message_processor import (
    STRICT_VALIDATION,
    MessageProcessor,
    MessageProcessorOptions,
)

log = logging.getLogger(__name__)

VERSION = "1.0"
VALIDATION = STRICT_VALIDATION.model_copy(update={"allow_orphan_components": True})
CATALOG_ID = BasicCatalog().catalog_id
MAX_EVENT_STREAMS = 6
Message = dict[str, Any]
Component = dict[str, Any]


class A2uiProtocolError(RuntimeError):
    """A message the backend produced is not valid A2UI."""


class StreamCapacityError(RuntimeError):
    """The session already has its maximum number of open event streams."""


@dataclass
class Surface:
    components: dict[str, Component] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)


class Subscriber:
    """One renderer connection; dropped when it falls too far behind."""

    def __init__(self, limit: int) -> None:
        self.queue: asyncio.Queue[Message | None] = asyncio.Queue(maxsize=limit)
        self.closed = False

    def offer(self, message: Message | None) -> bool:
        try:
            self.queue.put_nowait(message)
        except asyncio.QueueFull:
            self.closed = True
            return False
        return True


def _pointer(path: str) -> list[str]:
    if path in ("", "/"):
        return []
    if not path.startswith("/"):
        raise A2uiProtocolError(f"data model paths are JSON Pointers: {path!r}")
    return [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]


def _assign(model: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    keys = _pointer(path)
    if not keys:
        return copy.deepcopy(value)
    node = model
    for key in keys[:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            child = node[key] = {}
        node = child
    node[keys[-1]] = copy.deepcopy(value)
    return model


class SurfaceHub:
    """Owns the A2UI surfaces of one session and streams their messages."""

    def __init__(self, *, subscriber_limit: int = 512) -> None:
        self._surfaces: dict[str, Surface] = {}
        self._subscribers: set[Subscriber] = set()
        self._subscriber_limit = subscriber_limit
        self._closed = False
        self._validator = MessageProcessor(
            [BasicCatalog()],
            options=MessageProcessorOptions(validation_config=VALIDATION),
        )

    def __contains__(self, surface_id: str) -> bool:
        return surface_id in self._surfaces

    def data(self, surface_id: str) -> dict[str, Any]:
        return copy.deepcopy(self._surfaces[surface_id].data)

    def components(self, surface_id: str) -> dict[str, Component]:
        return copy.deepcopy(self._surfaces[surface_id].components)

    def create(
        self, surface_id: str, components: list[Component], data: dict[str, Any]
    ) -> None:
        self._send(
            {
                "version": VERSION,
                "createSurface": {
                    "surfaceId": surface_id,
                    "catalogId": CATALOG_ID,
                    "components": components,
                    "dataModel": data,
                },
            }
        )
        self._surfaces[surface_id] = Surface(
            {item["id"]: item for item in copy.deepcopy(components)},
            copy.deepcopy(data),
        )

    def update_components(self, surface_id: str, components: list[Component]) -> None:
        self._send(
            {
                "version": VERSION,
                "updateComponents": {"surfaceId": surface_id, "components": components},
            }
        )
        surface = self._surfaces[surface_id]
        for item in copy.deepcopy(components):
            surface.components[item["id"]] = item

    def update_data(self, surface_id: str, path: str, value: Any) -> None:
        _pointer(path)
        self._send(
            {
                "version": VERSION,
                "updateDataModel": {
                    "surfaceId": surface_id,
                    "path": path,
                    "value": value,
                },
            }
        )
        surface = self._surfaces[surface_id]
        surface.data = _assign(surface.data, path, value)

    def delete(self, surface_id: str) -> None:
        self._send({"version": VERSION, "deleteSurface": {"surfaceId": surface_id}})
        del self._surfaces[surface_id]

    def snapshot(self) -> Iterator[Message]:
        """One `createSurface` per surface with its current state."""
        for surface_id, surface in self._surfaces.items():
            yield {
                "version": VERSION,
                "createSurface": {
                    "surfaceId": surface_id,
                    "catalogId": CATALOG_ID,
                    "components": list(copy.deepcopy(surface.components).values()),
                    "dataModel": copy.deepcopy(surface.data),
                },
            }

    def subscribe(self) -> Subscriber:
        if self._closed:
            subscriber = Subscriber(self._subscriber_limit)
            subscriber.closed = True
            return subscriber
        if len(self._subscribers) >= MAX_EVENT_STREAMS:
            raise StreamCapacityError("Too many event streams for this session")
        subscriber = Subscriber(self._subscriber_limit)
        for message in self.snapshot():
            if not subscriber.offer(message):
                log.error("A2UI snapshot exceeded the subscriber queue capacity")
                break
        self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: Subscriber) -> None:
        self._subscribers.discard(subscriber)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for subscriber in tuple(self._subscribers):
            subscriber.offer(None)
        self._subscribers.clear()
        self._validator.dispose()

    def _send(self, message: Message) -> None:
        if errors := self._validator.process_messages_with_errors(message):
            raise A2uiProtocolError(str(errors[0]["error"]))
        for subscriber in tuple(self._subscribers):
            if not subscriber.closed and not subscriber.offer(message):
                # Keep its slot until the response closes, even if writes are blocked.
                log.warning("Dropping an A2UI subscriber that fell behind")
