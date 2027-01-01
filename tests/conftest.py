"""Shared pytest fixtures for FQP tests."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import psycopg2
import pytest
from fastapi.testclient import TestClient

from scripts.local.sandbox import environment, require_test_database


def _protect_test_connections():
    # Guard the final libpq DSN, including direct connections outside the API pool.
    connect = psycopg2._connect

    def guarded(dsn, *args, **kwargs):
        require_test_database(dsn)
        return connect(dsn, *args, **kwargs)

    psycopg2._connect = guarded
    test = environment("test")
    for key in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE"):
        os.environ.pop(key, None)
    if not os.environ.get("DATABASE_URL"):
        for key in ("PGHOST", "PGPORT", "PGUSER", "PGDATABASE"):
            os.environ[key] = test[key]
    for key in ("FQP_ADMIN_PASSWORD_FILE", "REDIS_URL"):
        os.environ[key] = test[key]
    if os.environ.get("DATABASE_URL"):
        require_test_database(os.environ["DATABASE_URL"])


_protect_test_connections()
from apps.backend.src.app import create_app  # noqa: E402


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """FastAPI TestClient with explicit test-only authentication bypass."""
    monkeypatch.setenv("FQP_AUTH_MODE", "none")
    app = create_app()
    return TestClient(app)


@pytest.fixture
def mock_conn():
    """Create a MagicMock that simulates a psycopg2 connection with cursor.

    Returns (conn, cursor) tuple. The cursor is a MagicMock that can be
    configured with side_effect for specific test scenarios.
    """
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor
    cursor.fetchone.return_value = None
    cursor.fetchall.return_value = []
    cursor.description = []
    return conn, cursor
