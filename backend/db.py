"""SQLite database connection management and schema initialization."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from backend.config import get_settings


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    url TEXT NOT NULL,
    method TEXT NOT NULL DEFAULT 'GET',
    expected_status INTEGER NOT NULL DEFAULT 200,
    sla_latency_ms REAL NOT NULL DEFAULT 500.0,
    sla_error_rate_pct REAL NOT NULL DEFAULT 5.0,
    timeout_sec REAL NOT NULL DEFAULT 5.0,
    probe_interval_sec INTEGER NOT NULL DEFAULT 60,
    failure_threshold INTEGER NOT NULL DEFAULT 2,
    enabled INTEGER NOT NULL DEFAULT 1,
    environment TEXT NOT NULL DEFAULT 'production',
    owner_team TEXT NOT NULL DEFAULT 'platform-sre',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS probe_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id INTEGER NOT NULL,
    checked_at TEXT NOT NULL,
    status_code INTEGER,
    latency_ms REAL NOT NULL,
    success INTEGER NOT NULL,
    sla_breached INTEGER NOT NULL,
    error_message TEXT,
    FOREIGN KEY (service_id) REFERENCES services(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_probe_runs_service_checked
    ON probe_runs(service_id, checked_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'resolved')),
    severity TEXT NOT NULL CHECK (severity IN ('warning', 'critical')),
    title TEXT NOT NULL,
    trigger_reason TEXT NOT NULL,
    resolution_note TEXT,
    opened_at TEXT NOT NULL,
    resolved_at TEXT,
    acknowledged_at TEXT,
    acknowledged_by TEXT,
    breach_count INTEGER NOT NULL DEFAULT 1,
    last_latency_ms REAL,
    last_status_code INTEGER,
    FOREIGN KEY (service_id) REFERENCES services(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_incidents_service_status
    ON incidents(service_id, status, opened_at DESC);
"""


def resolve_db_path(db_path: Path | str | None = None) -> Path:
    """Resolve database path from explicit argument or configured settings."""
    if db_path is not None:
        return Path(db_path)
    return get_settings().db_path


def init_db(db_path: Path | str | None = None) -> Path:
    """Create database directory and initialize schema idempotently."""
    target = resolve_db_path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target, timeout=15.0) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    return target


@contextmanager
def get_connection(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection with foreign keys and Row factory."""
    target = resolve_db_path(db_path)
    conn = sqlite3.connect(target, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
