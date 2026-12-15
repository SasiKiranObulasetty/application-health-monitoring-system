"""Pytest fixtures providing an isolated temporary SQLite DB and FastAPI TestClient."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


PROJ_DIR = Path(__file__).resolve().parent.parent
if str(PROJ_DIR) not in sys.path:
    sys.path.insert(0, str(PROJ_DIR))

from backend.app import create_app  # noqa: E402
from backend.db import init_db  # noqa: E402


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a fresh SQLite DB per test function and point env config to it."""
    db_path = tmp_path / "test_health_monitor.db"
    monkeypatch.setenv("HEALTH_MONITOR_DB_PATH", str(db_path))
    monkeypatch.setenv("SEED_DEMO_DATA", "false")
    monkeypatch.setenv("ALLOW_LOCAL_TARGETS", "true")
    init_db(db_path)
    return db_path


@pytest.fixture()
def client(isolated_db: Path) -> TestClient:
    """Provide a FastAPI TestClient wired to the isolated temporary DB."""
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client
