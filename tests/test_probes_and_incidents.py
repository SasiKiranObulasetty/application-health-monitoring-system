"""Async httpx probe execution tests (200 vs 500 vs slow) and incident auto-open/auto-resolve."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from backend.app import create_app
from backend.db import get_connection
from backend.models import ServiceCreate, ServiceUpdate
from backend.services.incidents import list_incidents
from backend.services.prober import probe_service_by_id
from backend.services.repository import create_service, update_service


def test_live_async_httpx_probe_200_vs_500_vs_slow(isolated_db: Path):
    app = create_app()
    transport = httpx.ASGITransport(app=app)

    healthy_svc = create_service(
        ServiceCreate(
            name="Healthy Service",
            url="http://testserver/demo-healthy",
            sla_latency_ms=500.0,
            failure_threshold=1,
        ),
        db_path=isolated_db,
    )
    failing_svc = create_service(
        ServiceCreate(
            name="Failing 500 Service",
            url="http://testserver/demo-flaky?mode=fail",
            sla_latency_ms=500.0,
            failure_threshold=1,
        ),
        db_path=isolated_db,
    )
    slow_svc = create_service(
        ServiceCreate(
            name="Slow SLA Service",
            url="http://testserver/demo-flaky?mode=slow&delay_ms=140",
            sla_latency_ms=40.0,
            failure_threshold=1,
        ),
        db_path=isolated_db,
    )

    async def _run_probes():
        r_ok = await probe_service_by_id(healthy_svc.id, db_path=isolated_db, transport=transport)
        r_fail = await probe_service_by_id(failing_svc.id, db_path=isolated_db, transport=transport)
        r_slow = await probe_service_by_id(slow_svc.id, db_path=isolated_db, transport=transport)
        return r_ok, r_fail, r_slow

    r_ok, r_fail, r_slow = asyncio.run(_run_probes())

    # 200 OK within SLA
    assert r_ok.probe.status_code == 200
    assert r_ok.probe.success is True
    assert r_ok.probe.sla_breached is False
    assert r_ok.health_state == "up"
    assert r_ok.incident_action == "none"

    # 500 failure opens critical incident & sets down
    assert r_fail.probe.status_code == 500
    assert r_fail.probe.success is False
    assert r_fail.probe.sla_breached is True
    assert r_fail.health_state == "down"
    assert r_fail.incident_action == "opened"
    assert r_fail.incident is not None
    assert r_fail.incident.severity == "critical"
    assert r_fail.incident.status == "open"

    # Slow 200 exceeding 40ms SLA opens warning incident & sets degraded
    assert r_slow.probe.status_code == 200
    assert r_slow.probe.success is True
    assert r_slow.probe.latency_ms >= 100.0
    assert r_slow.probe.sla_breached is True
    assert r_slow.health_state == "degraded"
    assert r_slow.incident_action == "opened"
    assert r_slow.incident is not None
    assert r_slow.incident.severity == "warning"


def test_incident_auto_open_dedup_and_auto_resolve_on_recovery(isolated_db: Path):
    """Verify outage opens once, increments breach_count, and auto-resolves upon recovery."""
    dynamic_app = FastAPI()
    state = {"healthy": False}

    @dynamic_app.get("/target")
    async def target_endpoint():
        if state["healthy"]:
            return {"status": "ok"}
        return JSONResponse(status_code=500, content={"status": "down"})

    transport = httpx.ASGITransport(app=dynamic_app)
    svc = create_service(
        ServiceCreate(
            name="Recoverable API",
            url="http://testserver/target",
            sla_latency_ms=500.0,
            failure_threshold=1,
        ),
        db_path=isolated_db,
    )

    async def _step():
        return await probe_service_by_id(svc.id, db_path=isolated_db, transport=transport)

    first = asyncio.run(_step())
    assert first.incident_action == "opened"
    assert first.incident is not None
    incident_id = first.incident.id

    second = asyncio.run(_step())
    assert second.incident_action == "updated"
    assert second.incident is not None
    assert second.incident.id == incident_id
    assert second.incident.breach_count == 2

    # Service recovers
    state["healthy"] = True
    third = asyncio.run(_step())
    assert third.probe.status_code == 200
    assert third.probe.success is True
    assert third.health_state == "up"
    assert third.incident_action == "resolved"
    assert third.incident is not None
    assert third.incident.id == incident_id
    assert third.incident.status == "resolved"
    assert third.incident.resolved_at is not None
    assert "Auto-resolved" in (third.incident.resolution_note or "")

    with get_connection(isolated_db) as conn:
        open_incidents = list_incidents(conn, status="open", service_id=svc.id)
        all_incidents = list_incidents(conn, status="all", service_id=svc.id)
    assert len(open_incidents) == 0
    assert len(all_incidents) == 1


def test_failure_threshold_hysteresis_and_timeout_handling(isolated_db: Path):
    class TimeoutTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("simulated connect timeout", request=request)

    svc = create_service(
        ServiceCreate(
            name="Threshold-2 Service",
            url="https://example.invalid/health",
            sla_latency_ms=200.0,
            sla_error_rate_pct=100.0,
            failure_threshold=2,
            timeout_sec=1.0,
        ),
        db_path=isolated_db,
    )
    transport = TimeoutTransport()

    first = asyncio.run(probe_service_by_id(svc.id, db_path=isolated_db, transport=transport))
    assert first.probe.success is False
    assert first.probe.status_code is None
    assert "timeout" in (first.probe.error_message or "").lower()
    assert first.health_state == "degraded"
    assert first.incident_action == "none"

    second = asyncio.run(probe_service_by_id(svc.id, db_path=isolated_db, transport=transport))
    assert second.health_state == "down"
    assert second.incident_action == "opened"
    assert second.incident is not None
    assert second.incident.severity == "critical"

    # Also verify SLA update works cleanly
    updated = update_service(svc.id, ServiceUpdate(failure_threshold=3), db_path=isolated_db)
    assert updated.failure_threshold == 3
