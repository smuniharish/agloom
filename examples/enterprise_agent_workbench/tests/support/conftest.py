from __future__ import annotations

import pytest
from backend.chatbot.store import Store


@pytest.fixture
def store() -> Store:
    return Store()
