"""Template: an Agloom observer that ships runtime events to your own sink.

Replace `sink` with your exporter (a queue, a log shipper, a metrics client).
Keep `on_event` fast and non-blocking: it runs inline with the agent. Agloom
logs and skips an observer that raises, so a failure here never changes a run.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agloom import AgentEvent, Observer

Record = dict[str, Any]


class AuditTrailObserver(Observer):
    """Forwards one flat record per Agloom event to a sink."""

    def __init__(self, sink: Callable[[Record], None] | None = None) -> None:
        self.records: list[Record] = []
        self._sink = sink or self.records.append
        self._closed = False

    def on_event(self, event: AgentEvent) -> None:
        """Record one runtime event."""
        if self._closed:
            return
        self._sink(
            {
                "event": str(event.name),
                "agent_id": event.agent_id,
                "run_id": event.run_id,
                "topology": event.topology,
                "at": event.timestamp.isoformat(),
                # Payloads never contain prompts, tool arguments, or credentials.
                "payload": dict(event.payload),
            }
        )

    def flush(self) -> None:
        """Flush buffered records; this sink writes immediately."""

    def shutdown(self) -> None:
        """Stop forwarding. Safe to call more than once."""
        self.flush()
        self._closed = True
