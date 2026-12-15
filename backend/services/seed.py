"""Demo service seed helper backed by data/seed_services.json."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import HTTPException

from backend.config import BASE_DIR
from backend.models import ServiceCreate, ServiceSummary
from backend.services.repository import create_service, list_services


SEED_FILE = BASE_DIR / "data" / "seed_services.json"


def load_seed_definitions() -> list[dict[str, object]]:
    if not SEED_FILE.exists():
        return []
    raw = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    return raw if isinstance(raw, list) else []


def seed_demo_services(
    *,
    base_url: str,
    db_path: Path | str | None = None,
) -> list[ServiceSummary]:
    """Create demo services pointing at local /demo-* endpoints if not already present."""
    clean_base = base_url.rstrip("/")
    existing_names = {s.name.lower() for s in list_services(db_path=db_path)}
    created: list[ServiceSummary] = []

    for item in load_seed_definitions():
        name = str(item["name"])
        if name.lower() in existing_names:
            continue
        path = str(item["path"])
        payload = ServiceCreate(
            name=name,
            url=f"{clean_base}{path}",
            method=str(item.get("method", "GET")),  # type: ignore[arg-type]
            expected_status=int(item.get("expected_status", 200)),
            sla_latency_ms=float(item.get("sla_latency_ms", 250.0)),
            sla_error_rate_pct=float(item.get("sla_error_rate_pct", 5.0)),
            timeout_sec=float(item.get("timeout_sec", 3.0)),
            probe_interval_sec=int(item.get("probe_interval_sec", 30)),
            failure_threshold=int(item.get("failure_threshold", 1)),
            environment=str(item.get("environment", "production")),
            owner_team=str(item.get("owner_team", "platform-sre")),
        )
        try:
            created.append(create_service(payload, db_path=db_path))
        except HTTPException:
            # Skip any race/conflict safely.
            continue

    return created
