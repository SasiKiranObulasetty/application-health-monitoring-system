"""SQLite repository functions for services, probe telemetry, and incidents."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi import HTTPException, status

from backend.config import get_settings
from backend.db import get_connection
from backend.models import (
    IncidentResponse,
    OverviewMetrics,
    ProbeRunResponse,
    ServiceCreate,
    ServiceDetailResponse,
    ServiceSummary,
    ServiceUpdate,
)
from backend.services.incidents import (
    get_incident_by_id,
    list_incidents,
    utc_now_iso,
)
from backend.services.metrics import classify_health_state, compute_service_metrics


def row_to_probe(row: sqlite3.Row) -> ProbeRunResponse:
    return ProbeRunResponse(
        id=int(row["id"]),
        service_id=int(row["service_id"]),
        checked_at=row["checked_at"],
        status_code=row["status_code"],
        latency_ms=float(row["latency_ms"]),
        success=bool(row["success"]),
        sla_breached=bool(row["sla_breached"]),
        error_message=row["error_message"],
    )


def fetch_service_probes(
    conn: sqlite3.Connection,
    service_id: int,
    *,
    limit: int = 50,
) -> list[ProbeRunResponse]:
    rows = conn.execute(
        """
        SELECT *
        FROM probe_runs
        WHERE service_id = ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (service_id, limit),
    ).fetchall()
    return [row_to_probe(r) for r in rows]


def build_service_summary(
    conn: sqlite3.Connection,
    service_row: sqlite3.Row,
    *,
    rolling_window_size: int = 50,
    recent_limit: int = 12,
) -> ServiceSummary:
    service_id = int(service_row["id"])
    window_probes = fetch_service_probes(conn, service_id, limit=rolling_window_size)
    metrics = compute_service_metrics(window_probes)
    health_state = classify_health_state(
        probes_newest_first=window_probes,
        metrics=metrics,
        sla_latency_ms=float(service_row["sla_latency_ms"]),
        sla_error_rate_pct=float(service_row["sla_error_rate_pct"]),
        failure_threshold=int(service_row["failure_threshold"]),
    )
    open_incident_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM incidents WHERE service_id = ? AND status = 'open'",
            (service_id,),
        ).fetchone()[0]
    )
    return ServiceSummary(
        id=service_id,
        name=service_row["name"],
        url=service_row["url"],
        method=service_row["method"],
        expected_status=int(service_row["expected_status"]),
        sla_latency_ms=float(service_row["sla_latency_ms"]),
        sla_error_rate_pct=float(service_row["sla_error_rate_pct"]),
        timeout_sec=float(service_row["timeout_sec"]),
        probe_interval_sec=int(service_row["probe_interval_sec"]),
        failure_threshold=int(service_row["failure_threshold"]),
        enabled=bool(service_row["enabled"]),
        environment=service_row["environment"],
        owner_team=service_row["owner_team"],
        created_at=service_row["created_at"],
        updated_at=service_row["updated_at"],
        health_state=health_state,
        latest_probe=window_probes[0] if window_probes else None,
        metrics=metrics,
        open_incident_count=open_incident_count,
        recent_probes=window_probes[:recent_limit],
    )


def get_service_row_or_404(conn: sqlite3.Connection, service_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM services WHERE id = ?", (service_id,)).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Service {service_id} not found.",
        )
    return row


def list_services(
    *,
    db_path: Path | str | None = None,
    health_filter: str | None = None,
) -> list[ServiceSummary]:
    window_size = get_settings().rolling_window_size
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM services ORDER BY id ASC").fetchall()
        summaries = [
            build_service_summary(conn, row, rolling_window_size=window_size)
            for row in rows
        ]
    if health_filter in {"up", "degraded", "down", "unknown"}:
        return [s for s in summaries if s.health_state == health_filter]
    return summaries


def create_service(
    payload: ServiceCreate,
    *,
    db_path: Path | str | None = None,
) -> ServiceSummary:
    now = utc_now_iso()
    window_size = get_settings().rolling_window_size
    with get_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM services WHERE LOWER(name) = LOWER(?)",
            (payload.name,),
        ).fetchone()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Service named '{payload.name}' already exists.",
            )

        cursor = conn.execute(
            """
            INSERT INTO services (
                name, url, method, expected_status, sla_latency_ms,
                sla_error_rate_pct, timeout_sec, probe_interval_sec,
                failure_threshold, enabled, environment, owner_team,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.name,
                payload.url,
                payload.method,
                payload.expected_status,
                payload.sla_latency_ms,
                payload.sla_error_rate_pct,
                payload.timeout_sec,
                payload.probe_interval_sec,
                payload.failure_threshold,
                1 if payload.enabled else 0,
                payload.environment,
                payload.owner_team,
                now,
                now,
            ),
        )
        row = get_service_row_or_404(conn, int(cursor.lastrowid))
        return build_service_summary(conn, row, rolling_window_size=window_size)


def get_service_detail(
    service_id: int,
    *,
    db_path: Path | str | None = None,
    probe_limit: int = 50,
) -> ServiceDetailResponse:
    window_size = get_settings().rolling_window_size
    with get_connection(db_path) as conn:
        row = get_service_row_or_404(conn, service_id)
        summary = build_service_summary(conn, row, rolling_window_size=window_size)
        probes = fetch_service_probes(conn, service_id, limit=probe_limit)
        incidents = list_incidents(conn, service_id=service_id, limit=50)
    return ServiceDetailResponse(service=summary, probes=probes, incidents=incidents)


def update_service(
    service_id: int,
    payload: ServiceUpdate,
    *,
    db_path: Path | str | None = None,
) -> ServiceSummary:
    updates = payload.model_dump(exclude_unset=True)
    window_size = get_settings().rolling_window_size
    with get_connection(db_path) as conn:
        row = get_service_row_or_404(conn, service_id)
        if not updates:
            return build_service_summary(conn, row, rolling_window_size=window_size)

        if "name" in updates and updates["name"] is not None:
            conflict = conn.execute(
                "SELECT id FROM services WHERE LOWER(name) = LOWER(?) AND id != ?",
                (updates["name"], service_id),
            ).fetchone()
            if conflict is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Service named '{updates['name']}' already exists.",
                )

        if "enabled" in updates and updates["enabled"] is not None:
            updates["enabled"] = 1 if updates["enabled"] else 0

        updates["updated_at"] = utc_now_iso()
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        values = list(updates.values()) + [service_id]
        conn.execute(f"UPDATE services SET {set_clause} WHERE id = ?", values)
        updated_row = get_service_row_or_404(conn, service_id)
        return build_service_summary(conn, updated_row, rolling_window_size=window_size)


def delete_service(service_id: int, *, db_path: Path | str | None = None) -> None:
    with get_connection(db_path) as conn:
        get_service_row_or_404(conn, service_id)
        conn.execute("DELETE FROM services WHERE id = ?", (service_id,))


def get_service_probes(
    service_id: int,
    *,
    db_path: Path | str | None = None,
    limit: int = 50,
) -> list[ProbeRunResponse]:
    with get_connection(db_path) as conn:
        get_service_row_or_404(conn, service_id)
        return fetch_service_probes(conn, service_id, limit=limit)


def get_overview_metrics(*, db_path: Path | str | None = None) -> OverviewMetrics:
    services = list_services(db_path=db_path)
    up_count = sum(1 for s in services if s.health_state == "up")
    degraded_count = sum(1 for s in services if s.health_state == "degraded")
    down_count = sum(1 for s in services if s.health_state == "down")
    unknown_count = sum(1 for s in services if s.health_state == "unknown")
    enabled_services = sum(1 for s in services if s.enabled)

    with get_connection(db_path) as conn:
        open_incidents = int(
            conn.execute("SELECT COUNT(*) FROM incidents WHERE status = 'open'").fetchone()[0]
        )
        resolved_incidents = int(
            conn.execute("SELECT COUNT(*) FROM incidents WHERE status = 'resolved'").fetchone()[0]
        )
        total_probes = int(conn.execute("SELECT COUNT(*) FROM probe_runs").fetchone()[0])

    sampled = [s for s in services if s.metrics.sample_count > 0]
    global_uptime = (
        round(sum(s.metrics.uptime_pct for s in sampled) / len(sampled), 2)
        if sampled
        else 100.0
    )
    fleet_p95 = (
        round(sum(s.metrics.p95_ms for s in sampled) / len(sampled), 2)
        if sampled
        else 0.0
    )

    return OverviewMetrics(
        total_services=len(services),
        enabled_services=enabled_services,
        up_count=up_count,
        degraded_count=degraded_count,
        down_count=down_count,
        unknown_count=unknown_count,
        open_incidents=open_incidents,
        resolved_incidents=resolved_incidents,
        global_uptime_pct=global_uptime,
        fleet_p95_ms=fleet_p95,
        total_probes_recorded=total_probes,
    )


def acknowledge_incident(
    incident_id: int,
    acknowledged_by: str,
    *,
    db_path: Path | str | None = None,
) -> IncidentResponse:
    with get_connection(db_path) as conn:
        incident = get_incident_by_id(conn, incident_id)
        if incident is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Incident {incident_id} not found.",
            )
        if incident.status != "open":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Incident {incident_id} is already resolved.",
            )
        conn.execute(
            """
            UPDATE incidents
            SET acknowledged_at = ?, acknowledged_by = ?
            WHERE id = ?
            """,
            (utc_now_iso(), acknowledged_by.strip(), incident_id),
        )
        updated = get_incident_by_id(conn, incident_id)
        assert updated is not None
        return updated


def resolve_incident_manually(
    incident_id: int,
    resolution_note: str,
    *,
    db_path: Path | str | None = None,
) -> IncidentResponse:
    with get_connection(db_path) as conn:
        incident = get_incident_by_id(conn, incident_id)
        if incident is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Incident {incident_id} not found.",
            )
        if incident.status == "resolved":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Incident {incident_id} is already resolved.",
            )
        conn.execute(
            """
            UPDATE incidents
            SET status = 'resolved',
                resolved_at = ?,
                resolution_note = ?
            WHERE id = ?
            """,
            (utc_now_iso(), resolution_note.strip(), incident_id),
        )
        updated = get_incident_by_id(conn, incident_id)
        assert updated is not None
        return updated
