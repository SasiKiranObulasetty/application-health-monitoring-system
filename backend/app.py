"""FastAPI application entrypoint for PulseWatch Application Health Monitor."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import BASE_DIR, get_settings
from backend.db import get_connection, init_db
from backend.models import (
    IncidentAcknowledgeRequest,
    IncidentResolveRequest,
    IncidentResponse,
    OverviewMetrics,
    ProbeExecutionResult,
    ProbeRunResponse,
    ProbeSweepResponse,
    ServiceCreate,
    ServiceDetailResponse,
    ServiceSummary,
    ServiceUpdate,
)
from backend.services.incidents import list_incidents, utc_now_iso
from backend.services.prober import probe_all_enabled_services, probe_service_by_id
from backend.services.repository import (
    acknowledge_incident,
    create_service,
    delete_service,
    get_overview_metrics,
    get_service_detail,
    get_service_probes,
    list_services,
    resolve_incident_manually,
    update_service,
)
from backend.services.seed import seed_demo_services


FRONTEND_DIR = BASE_DIR / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize SQLite schema and runtime state on startup."""
    settings = get_settings()
    init_db(settings.db_path)
    app.state.flaky_counter = 0
    if settings.seed_demo_data:
        seed_demo_services(base_url="http://127.0.0.1:8000", db_path=settings.db_path)
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="SRE / DevOps Application Health Monitoring System with async HTTP probing, SLA percentiles, and automated incident lifecycle.",
        lifespan=lifespan,
    )
    app.state.flaky_counter = 0

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def serve_dashboard():
        index_path = FRONTEND_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Frontend index.html not found.",
            )
        return FileResponse(index_path)

    @app.get("/health")
    async def health_check() -> dict[str, str]:
        """Liveness and SQLite connectivity check."""
        db_path = get_settings().db_path
        init_db(db_path)
        with get_connection(db_path) as conn:
            conn.execute("SELECT 1").fetchone()
        return {
            "status": "ok",
            "service": "application-health-monitoring-system",
            "timestamp": utc_now_iso(),
        }

    @app.get("/demo-healthy")
    async def demo_healthy() -> dict[str, str]:
        """Deterministic healthy target endpoint for local probe verification."""
        return {
            "status": "healthy",
            "component": "demo-healthy",
            "timestamp": utc_now_iso(),
        }

    @app.get("/demo-flaky")
    async def demo_flaky(
        request: Request,
        mode: Literal["auto", "ok", "fail", "slow"] = Query(default="auto"),
        delay_ms: int = Query(default=180, ge=10, le=3000),
    ):
        """Simulated flaky target endpoint supporting ok, fail (500), slow, and cyclic modes."""
        selected = mode
        if selected == "auto":
            counter = getattr(request.app.state, "flaky_counter", 0) + 1
            request.app.state.flaky_counter = counter
            slot = counter % 4
            if slot == 3:
                selected = "slow"
            elif slot == 0:
                selected = "fail"
            else:
                selected = "ok"

        if selected == "fail":
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content={
                    "status": "error",
                    "component": "demo-flaky",
                    "reason": "Simulated upstream 500 error",
                    "timestamp": utc_now_iso(),
                },
            )

        if selected == "slow":
            await asyncio.sleep(delay_ms / 1000.0)
            return {
                "status": "degraded-latency",
                "component": "demo-flaky",
                "simulated_delay_ms": delay_ms,
                "timestamp": utc_now_iso(),
            }

        return {
            "status": "healthy",
            "component": "demo-flaky",
            "timestamp": utc_now_iso(),
        }

    @app.get("/api/overview", response_model=OverviewMetrics)
    async def api_overview() -> OverviewMetrics:
        init_db()
        return get_overview_metrics()

    @app.get("/api/services", response_model=list[ServiceSummary])
    async def api_list_services(
        health: Literal["up", "degraded", "down", "unknown"] | None = Query(default=None),
    ) -> list[ServiceSummary]:
        init_db()
        return list_services(health_filter=health)

    @app.post("/api/services", response_model=ServiceSummary, status_code=status.HTTP_201_CREATED)
    async def api_create_service(payload: ServiceCreate) -> ServiceSummary:
        init_db()
        return create_service(payload)

    @app.get("/api/services/{service_id}", response_model=ServiceDetailResponse)
    async def api_get_service_detail(
        service_id: int,
        limit: int = Query(default=50, ge=1, le=200),
    ) -> ServiceDetailResponse:
        init_db()
        return get_service_detail(service_id, probe_limit=limit)

    @app.patch("/api/services/{service_id}", response_model=ServiceSummary)
    async def api_update_service(service_id: int, payload: ServiceUpdate) -> ServiceSummary:
        init_db()
        return update_service(service_id, payload)

    @app.delete("/api/services/{service_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def api_delete_service(service_id: int) -> None:
        init_db()
        delete_service(service_id)

    @app.get("/api/services/{service_id}/probes", response_model=list[ProbeRunResponse])
    async def api_get_service_probes(
        service_id: int,
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[ProbeRunResponse]:
        init_db()
        return get_service_probes(service_id, limit=limit)

    @app.post("/api/services/{service_id}/probe", response_model=ProbeExecutionResult)
    async def api_probe_service(service_id: int, request: Request) -> ProbeExecutionResult:
        init_db()
        return await probe_service_by_id(service_id, asgi_app=request.app)

    @app.post("/api/probes/run-all", response_model=ProbeSweepResponse)
    async def api_probe_all(request: Request) -> ProbeSweepResponse:
        init_db()
        return await probe_all_enabled_services(asgi_app=request.app)

    @app.get("/api/incidents", response_model=list[IncidentResponse])
    async def api_list_incidents(
        status_filter: Literal["open", "resolved", "all"] = Query(default="all", alias="status"),
        service_id: int | None = Query(default=None),
        severity: Literal["warning", "critical"] | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=300),
    ) -> list[IncidentResponse]:
        init_db()
        with get_connection() as conn:
            return list_incidents(
                conn,
                status=status_filter,
                service_id=service_id,
                severity=severity,
                limit=limit,
            )

    @app.post("/api/incidents/{incident_id}/acknowledge", response_model=IncidentResponse)
    async def api_acknowledge_incident(
        incident_id: int,
        payload: IncidentAcknowledgeRequest,
    ) -> IncidentResponse:
        init_db()
        return acknowledge_incident(incident_id, payload.acknowledged_by)

    @app.post("/api/incidents/{incident_id}/resolve", response_model=IncidentResponse)
    async def api_resolve_incident(
        incident_id: int,
        payload: IncidentResolveRequest,
    ) -> IncidentResponse:
        init_db()
        return resolve_incident_manually(incident_id, payload.resolution_note)

    @app.post("/api/demo/seed", response_model=list[ServiceSummary], status_code=status.HTTP_201_CREATED)
    async def api_seed_demo_services(request: Request) -> list[ServiceSummary]:
        init_db()
        base_url = str(request.base_url).rstrip("/")
        return seed_demo_services(base_url=base_url)

    return app


app = create_app()
