"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "health_monitor.db"


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_name: str
    app_env: str
    db_path: Path
    probe_timeout_seconds: float
    max_concurrent_probes: int
    allow_local_targets: bool
    seed_demo_data: bool
    rolling_window_size: int


def get_settings() -> Settings:
    """Build settings from environment variables with safe defaults."""
    raw_db = os.getenv("HEALTH_MONITOR_DB_PATH", "").strip()
    db_path = Path(raw_db) if raw_db else DEFAULT_DB_PATH
    return Settings(
        app_name=os.getenv("APP_NAME", "PulseWatch Application Health Monitor"),
        app_env=os.getenv("APP_ENV", "development"),
        db_path=db_path,
        probe_timeout_seconds=float(os.getenv("PROBE_TIMEOUT_SECONDS", "5.0")),
        max_concurrent_probes=max(1, int(os.getenv("MAX_CONCURRENT_PROBES", "10"))),
        allow_local_targets=_parse_bool(os.getenv("ALLOW_LOCAL_TARGETS"), True),
        seed_demo_data=_parse_bool(os.getenv("SEED_DEMO_DATA"), False),
        rolling_window_size=max(5, int(os.getenv("ROLLING_WINDOW_SIZE", "50"))),
    )
