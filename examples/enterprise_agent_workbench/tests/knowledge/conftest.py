from __future__ import annotations

import pytest
from backend.knowledge.index import KnowledgeBase


@pytest.fixture
def kb() -> KnowledgeBase:
    return KnowledgeBase()
