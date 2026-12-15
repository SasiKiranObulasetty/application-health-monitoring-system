"""Pydantic schemas for services, probe telemetry, metrics, and incidents."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.config import get_settings
from backend.services.url_validator import UnsafeTargetURLError, validate_target_url


ServiceHealthState = Literal["up", "degraded", "down", "unknown"]
IncidentStatus = Literal["open", "resolved"]
IncidentSeverity = Literal["warning", "critical"]
HttpMethod = Literal["GET", "HEAD"]


class ServiceCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    url: str = Field(..., min_length=8, max_length=500)
    method: HttpMethod = "GET"
    expected_status: int = Field(default=200, ge=100, le=599)
    sla_latency_ms: float = Field(default=500.0, gt=0.0, le=60000.0)
    sla_error_rate_pct: float = Field(default=5.0, ge=0.0, le=100.0)
    timeout_sec: float = Field(default=5.0, gt=0.1, le=30.0)
    probe_interval_sec: int = Field(default=60, ge=5, le=86400)
    failure_threshold: int = Field(default=2, ge=1, le=20)
    enabled: bool = True
    environment: str = Field(default="production", min_length=2, max_length=40)
    owner_team: str = Field(default="platform-sre", min_length=2, max_length=60)

    @field_validator("name", "environment", "owner_team")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        settings = get_settings()
        try:
            return validate_target_url(value, allow_local_targets=settings.allow_local_targets)
        except UnsafeTargetURLError as exc:
            raise ValueError(str(exc)) from exc


class ServiceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    url: str | None = Field(default=None, min_length=8, max_length=500)
    method: HttpMethod | None = None
    expected_status: int | None = Field(default=None, ge=100, le=599)
    sla_latency_ms: float | None = Field(default=None, gt=0.0, le=60000.0)
    sla_error_rate_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    timeout_sec: float | None = Field(default=None, gt=0.1, le=30.0)
    probe_interval_sec: int | None = Field(default=None, ge=5, le=86400)
    failure_threshold: int | None = Field(default=None, ge=1, le=20)
    enabled: bool | None = None
    environment: str | None = Field(default=None, min_length=2, max_length=40)
    owner_team: str | None = Field(default=None, min_length=2, max_length=60)

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        settings = get_settings()
        try:
            return validate_target_url(value, allow_local_targets=settings.allow_local_targets)
        except UnsafeTargetURLError as exc:
            raise ValueError(str(exc)) from exc


class ProbeRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    service_id: int
    checked_at: str
    status_code: int | None
    latency_ms: float
    success: bool
    sla_breached: bool
    error_message: str | None


class PercentileMetrics(BaseModel):
    sample_count: int
    p50_ms: float
    p95_ms: float
    p99_ms: float
    avg_ms: float
    min_ms: float
    max_ms: float
    uptime_pct: float
    error_rate_pct: float


class IncidentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    service_id: int
    service_name: str | None = None
    status: IncidentStatus
    severity: IncidentSeverity
    title: str
    trigger_reason: str
    resolution_note: str | None
    opened_at: str
    resolved_at: str | None
    acknowledged_at: str | None
    acknowledged_by: str | None
    breach_count: int
    last_latency_ms: float | None
    last_status_code: int | None
    duration_seconds: float


class IncidentAcknowledgeRequest(BaseModel):
    acknowledged_by: str = Field(default="oncall-sre", min_length=2, max_length=60)


class IncidentResolveRequest(BaseModel):
    resolution_note: str = Field(default="Resolved manually by operator.", min_length=3, max_length=300)


class ServiceSummary(BaseModel):
    id: int
    name: str
    url: str
    method: HttpMethod
    expected_status: int
    sla_latency_ms: float
    sla_error_rate_pct: float
    timeout_sec: float
    probe_interval_sec: int
    failure_threshold: int
    enabled: bool
    environment: str
    owner_team: str
    created_at: str
    updated_at: str
    health_state: ServiceHealthState
    latest_probe: ProbeRunResponse | None
    metrics: PercentileMetrics
    open_incident_count: int
    recent_probes: list[ProbeRunResponse]


class ServiceDetailResponse(BaseModel):
    service: ServiceSummary
    probes: list[ProbeRunResponse]
    incidents: list[IncidentResponse]


class ProbeExecutionResult(BaseModel):
    probe: ProbeRunResponse
    health_state: ServiceHealthState
    metrics: PercentileMetrics
    incident_action: Literal["none", "opened", "updated", "resolved"]
    incident: IncidentResponse | None


class ProbeSweepResponse(BaseModel):
    probed_count: int
    up_count: int
    degraded_count: int
    down_count: int
    results: list[ProbeExecutionResult]


class OverviewMetrics(BaseModel):
    total_services: int
    enabled_services: int
    up_count: int
    degraded_count: int
    down_count: int
    unknown_count: int
    open_incidents: int
    resolved_incidents: int
    global_uptime_pct: float
    fleet_p95_ms: float
    total_probes_recorded: int
