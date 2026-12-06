from __future__ import annotations

import pytest
from backend.rca.store import IncidentStore


@pytest.fixture
def store() -> IncidentStore:
    return IncidentStore()
