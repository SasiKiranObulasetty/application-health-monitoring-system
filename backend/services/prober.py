"""Async HTTP health probing engine using httpx with ASGI transport support."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from backend.config import get_settings
from backend.db import get_connection
from backend.models import ProbeExecutionResult, ProbeSweepResponse
from backend.services.incidents import evaluate_incident_transition, utc_now_iso
from backend.services.metrics import classify_health_state, compute_service_metrics
from backend.services.repository import (
    fetch_service_probes,
    get_service_row_or_404,
    row_to_probe,
)


async def execute_http_probe(
    *,
    url: str,
    method: str,
    expected_status: int,
    timeout_sec: float,
    sla_latency_ms: float,
    transport: httpx.AsyncBaseTransport | None = None,
    asgi_app: object | None = None,
) -> tuple[int | None, float, bool, bool, str | None]:
    """Execute a single async HTTP probe and measure wall-clock latency in ms."""
    effective_transport = transport
    if effective_transport is None and asgi_app is not None:
        if urlparse(url).hostname == "testserver":
            effective_transport = httpx.ASGITransport(app=asgi_app)  # type: ignore[arg-type]

    client_kwargs: dict[str, object] = {
        "timeout": httpx.Timeout(timeout_sec),
        "follow_redirects": False,
    }
    if effective_transport is not None:
        client_kwargs["transport"] = effective_transport

    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            response = await client.request(method, url)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        status_code = response.status_code
        if status_code == expected_status:
            success = True
            error_message = None
        else:
            success = False
            error_message = f"Unexpected HTTP {status_code} (expected {expected_status})"
        sla_breached = (not success) or (elapsed_ms > sla_latency_ms)
        return status_code, elapsed_ms, success, sla_breached, error_message
    except httpx.TimeoutException as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return None, elapsed_ms, False, True, f"Probe timeout after {timeout_sec:.1f}s: {exc}"
    except httpx.RequestError as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return None, elapsed_ms, False, True, f"Connection error: {exc}"


async def probe_service_by_id(
    service_id: int,
    *,
    db_path: Path | str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    asgi_app: object | None = None,
) -> ProbeExecutionResult:
    """Run an async health probe for one registered service and update telemetry/incidents."""
    settings = get_settings()
    with get_connection(db_path) as conn:
        service_row = get_service_row_or_404(conn, service_id)
        service_snapshot = dict(service_row)

    status_code, latency_ms, success, sla_breached, error_message = await execute_http_probe(
        url=str(service_snapshot["url"]),
        method=str(service_snapshot["method"]),
        expected_status=int(service_snapshot["expected_status"]),
        timeout_sec=float(service_snapshot["timeout_sec"]),
        sla_latency_ms=float(service_snapshot["sla_latency_ms"]),
        transport=transport,
        asgi_app=asgi_app,
    )

    checked_at = utc_now_iso()
    with get_connection(db_path) as conn:
        service_row = get_service_row_or_404(conn, service_id)
        cursor = conn.execute(
            """
            INSERT INTO probe_runs (
                service_id, checked_at, status_code, latency_ms,
                success, sla_breached, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                service_id,
                checked_at,
                status_code,
                latency_ms,
                1 if success else 0,
                1 if sla_breached else 0,
                error_message,
            ),
        )
        probe_row = conn.execute(
            "SELECT * FROM probe_runs WHERE id = ?",
            (int(cursor.lastrowid),),
        ).fetchone()
        assert probe_row is not None
        probe = row_to_probe(probe_row)

        window_probes = fetch_service_probes(
            conn, service_id, limit=settings.rolling_window_size
        )
        metrics = compute_service_metrics(window_probes)
        health_state = classify_health_state(
            probes_newest_first=window_probes,
            metrics=metrics,
            sla_latency_ms=float(service_row["sla_latency_ms"]),
            sla_error_rate_pct=float(service_row["sla_error_rate_pct"]),
            failure_threshold=int(service_row["failure_threshold"]),
        )
        incident_action, incident = evaluate_incident_transition(
            conn,
            service=service_row,
            probes_newest_first=window_probes,
            metrics=metrics,
        )

    return ProbeExecutionResult(
        probe=probe,
        health_state=health_state,
        metrics=metrics,
        incident_action=incident_action,
        incident=incident,
    )


async def probe_all_enabled_services(
    *,
    db_path: Path | str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    asgi_app: object | None = None,
) -> ProbeSweepResponse:
    """Concurrently probe all enabled services respecting max concurrency."""
    settings = get_settings()
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id FROM services WHERE enabled = 1 ORDER BY id ASC"
        ).fetchall()
    service_ids = [int(r["id"]) for r in rows]

    if not service_ids:
        return ProbeSweepResponse(
            probed_count=0,
            up_count=0,
            degraded_count=0,
            down_count=0,
            results=[],
        )

    semaphore = asyncio.Semaphore(settings.max_concurrent_probes)

    async def _bounded_probe(sid: int) -> ProbeExecutionResult:
        async with semaphore:
            return await probe_service_by_id(
                sid, db_path=db_path, transport=transport, asgi_app=asgi_app
            )

    results = await asyncio.gather(*[_bounded_probe(sid) for sid in service_ids])
    return ProbeSweepResponse(
        probed_count=len(results),
        up_count=sum(1 for r in results if r.health_state == "up"),
        degraded_count=sum(1 for r in results if r.health_state == "degraded"),
        down_count=sum(1 for r in results if r.health_state == "down"),
        results=results,
    )
