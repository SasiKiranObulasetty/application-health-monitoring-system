"""Incident lifecycle management: auto-open on SLA breach and auto-resolve on recovery."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Literal

from backend.models import IncidentResponse, PercentileMetrics, ProbeRunResponse
from backend.services.metrics import count_consecutive_breaches, count_consecutive_failures


IncidentAction = Literal["none", "opened", "updated", "resolved"]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _compute_duration_seconds(opened_at: str, resolved_at: str | None) -> float:
    start = datetime.fromisoformat(opened_at)
    end = datetime.fromisoformat(resolved_at) if resolved_at else datetime.now(timezone.utc)
    return max(0.0, round((end - start).total_seconds(), 2))


def row_to_incident(row: sqlite3.Row) -> IncidentResponse:
    """Convert a SQLite row (joined with service name if available) to IncidentResponse."""
    keys = row.keys()
    service_name = row["service_name"] if "service_name" in keys else None
    opened_at = row["opened_at"]
    resolved_at = row["resolved_at"]
    return IncidentResponse(
        id=row["id"],
        service_id=row["service_id"],
        service_name=service_name,
        status=row["status"],
        severity=row["severity"],
        title=row["title"],
        trigger_reason=row["trigger_reason"],
        resolution_note=row["resolution_note"],
        opened_at=opened_at,
        resolved_at=resolved_at,
        acknowledged_at=row["acknowledged_at"],
        acknowledged_by=row["acknowledged_by"],
        breach_count=row["breach_count"],
        last_latency_ms=row["last_latency_ms"],
        last_status_code=row["last_status_code"],
        duration_seconds=_compute_duration_seconds(opened_at, resolved_at),
    )


def get_open_incident(conn: sqlite3.Connection, service_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT i.*, s.name AS service_name
        FROM incidents i
        JOIN services s ON s.id = i.service_id
        WHERE i.service_id = ? AND i.status = 'open'
        ORDER BY i.id DESC
        LIMIT 1
        """,
        (service_id,),
    ).fetchone()


def get_incident_by_id(conn: sqlite3.Connection, incident_id: int) -> IncidentResponse | None:
    row = conn.execute(
        """
        SELECT i.*, s.name AS service_name
        FROM incidents i
        JOIN services s ON s.id = i.service_id
        WHERE i.id = ?
        """,
        (incident_id,),
    ).fetchone()
    return row_to_incident(row) if row else None


def list_incidents(
    conn: sqlite3.Connection,
    *,
    status: str = "all",
    service_id: int | None = None,
    severity: str | None = None,
    limit: int = 100,
) -> list[IncidentResponse]:
    clauses: list[str] = []
    params: list[object] = []

    if status in {"open", "resolved"}:
        clauses.append("i.status = ?")
        params.append(status)
    if service_id is not None:
        clauses.append("i.service_id = ?")
        params.append(service_id)
    if severity in {"warning", "critical"}:
        clauses.append("i.severity = ?")
        params.append(severity)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    rows = conn.execute(
        f"""
        SELECT i.*, s.name AS service_name
        FROM incidents i
        JOIN services s ON s.id = i.service_id
        {where_sql}
        ORDER BY CASE WHEN i.status = 'open' THEN 0 ELSE 1 END, i.id DESC
        LIMIT ?
        """,
        params,
    ).fetchall()
    return [row_to_incident(r) for r in rows]


def _build_breach_details(
    *,
    service: sqlite3.Row,
    latest_probe: ProbeRunResponse,
    metrics: PercentileMetrics,
    consecutive_failures: int,
) -> tuple[str, str, str]:
    service_name = service["name"]
    expected = int(service["expected_status"])
    sla_latency_ms = float(service["sla_latency_ms"])
    sla_error_rate_pct = float(service["sla_error_rate_pct"])

    if not latest_probe.success:
        severity = "critical" if consecutive_failures >= int(service["failure_threshold"]) else "warning"
        if latest_probe.status_code is not None:
            reason = (
                f"HTTP {latest_probe.status_code} received (expected {expected}); "
                f"consecutive failures={consecutive_failures}, error_rate={metrics.error_rate_pct:.2f}%."
            )
        else:
            detail = latest_probe.error_message or "request error"
            reason = (
                f"Probe error: {detail}; "
                f"consecutive failures={consecutive_failures}, error_rate={metrics.error_rate_pct:.2f}%."
            )
        title = f"{service_name}: Service availability failure"
        return severity, title, reason

    if latest_probe.sla_breached:
        title = f"{service_name}: Latency SLA breach"
        reason = (
            f"Probe latency {latest_probe.latency_ms:.2f}ms exceeded SLA threshold "
            f"{sla_latency_ms:.2f}ms (p95={metrics.p95_ms:.2f}ms)."
        )
        return "warning", title, reason

    title = f"{service_name}: Rolling SLA threshold breach"
    reason = (
        f"Rolling window breached SLA (error_rate={metrics.error_rate_pct:.2f}% vs "
        f"<= {sla_error_rate_pct:.2f}%, p95={metrics.p95_ms:.2f}ms vs <= {sla_latency_ms:.2f}ms)."
    )
    return "warning", title, reason


def evaluate_incident_transition(
    conn: sqlite3.Connection,
    *,
    service: sqlite3.Row,
    probes_newest_first: list[ProbeRunResponse],
    metrics: PercentileMetrics,
) -> tuple[IncidentAction, IncidentResponse | None]:
    """Open, update, or auto-resolve incidents based on latest probe & SLA state."""
    if not probes_newest_first:
        return "none", None

    latest = probes_newest_first[0]
    service_id = int(service["id"])
    failure_threshold = int(service["failure_threshold"])
    sla_latency_ms = float(service["sla_latency_ms"])
    sla_error_rate_pct = float(service["sla_error_rate_pct"])

    consecutive_failures = count_consecutive_failures(probes_newest_first)
    consecutive_breaches = count_consecutive_breaches(probes_newest_first)
    open_row = get_open_incident(conn, service_id)

    probe_unhealthy = (not latest.success) or latest.sla_breached

    if probe_unhealthy:
        should_open = (
            consecutive_breaches >= failure_threshold
            or (metrics.sample_count >= 2 and metrics.error_rate_pct > sla_error_rate_pct)
        )
        if not should_open and open_row is None:
            return "none", None

        severity, title, reason = _build_breach_details(
            service=service,
            latest_probe=latest,
            metrics=metrics,
            consecutive_failures=consecutive_failures,
        )

        if open_row is None:
            now = utc_now_iso()
            cursor = conn.execute(
                """
                INSERT INTO incidents (
                    service_id, status, severity, title, trigger_reason,
                    opened_at, breach_count, last_latency_ms, last_status_code
                ) VALUES (?, 'open', ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    service_id,
                    severity,
                    title,
                    reason,
                    now,
                    latest.latency_ms,
                    latest.status_code,
                ),
            )
            return "opened", get_incident_by_id(conn, int(cursor.lastrowid))

        # Escalate severity to critical if needed; never downgrade critical to warning mid-incident.
        next_severity = (
            "critical" if open_row["severity"] == "critical" or severity == "critical" else "warning"
        )
        conn.execute(
            """
            UPDATE incidents
            SET severity = ?,
                title = ?,
                trigger_reason = ?,
                breach_count = breach_count + 1,
                last_latency_ms = ?,
                last_status_code = ?
            WHERE id = ?
            """,
            (
                next_severity,
                title,
                reason,
                latest.latency_ms,
                latest.status_code,
                int(open_row["id"]),
            ),
        )
        return "updated", get_incident_by_id(conn, int(open_row["id"]))

    # Latest probe is healthy (status matched and latency within SLA).
    if open_row is not None:
        now = utc_now_iso()
        note = (
            f"Auto-resolved after healthy probe: HTTP {latest.status_code} in "
            f"{latest.latency_ms:.2f}ms (SLA <= {sla_latency_ms:.2f}ms)."
        )
        conn.execute(
            """
            UPDATE incidents
            SET status = 'resolved',
                resolved_at = ?,
                resolution_note = ?,
                last_latency_ms = ?,
                last_status_code = ?
            WHERE id = ?
            """,
            (
                now,
                note,
                latest.latency_ms,
                latest.status_code,
                int(open_row["id"]),
            ),
        )
        return "resolved", get_incident_by_id(conn, int(open_row["id"]))

    return "none", None
