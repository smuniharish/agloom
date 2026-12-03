"""The in-house audit service client. Each call takes about 300 ms."""

import time
from collections.abc import Sequence
from typing import Any


class AuditClient:
    def __init__(self, endpoint: str, token: str) -> None:
        self.endpoint = endpoint
        self._token = token
        self.sent: list[dict[str, Any]] = []

    def send_batch(self, records: Sequence[dict[str, Any]]) -> None:
        """Send records in one request; raises ConnectionError when down."""
        time.sleep(0.3)
        self.sent.extend(records)

    def close(self) -> None:
        """Release the connection."""
