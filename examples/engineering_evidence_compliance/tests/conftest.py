"""Fixtures shared by both areas' tests."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest
from backend.changes.stores import TABLES as CHANGES_TABLES
from backend.compliance.stores import TABLES as COMPLIANCE_TABLES
from backend.stores import open_pool
from psycopg_pool import ConnectionPool

from .support import POSTGRES_URL


@pytest.fixture
def pool() -> Iterator[ConnectionPool]:
    """A pool on a database emptied of both areas' tables and agentbarrier."""
    with psycopg.connect(POSTGRES_URL, autocommit=True) as connection:
        for table in (*COMPLIANCE_TABLES.values(), *CHANGES_TABLES.values()):
            connection.execute(f"DROP TABLE IF EXISTS {table}")
        connection.execute("DROP SCHEMA IF EXISTS agentbarrier CASCADE")
    shared = open_pool(POSTGRES_URL, max_size=4)
    yield shared
    shared.close()
