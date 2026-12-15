"""Unit tests for percentile math, health state classification, and URL validation."""

from __future__ import annotations

import pytest

from backend.models import ProbeRunResponse
from backend.services.metrics import (
    classify_health_state,
    compute_percentile,
    compute_service_metrics,
)
from backend.services.url_validator import UnsafeTargetURLError, validate_target_url


def _make_probe(
    probe_id: int,
    *,
    latency_ms: float,
    success: bool = True,
    sla_breached: bool = False,
    status_code: int | None = 200,
) -> ProbeRunResponse:
    return ProbeRunResponse(
        id=probe_id,
        service_id=1,
        checked_at="2026-12-14T10:00:00+00:00",
        status_code=status_code,
        latency_ms=latency_ms,
        success=success,
        sla_breached=sla_breached,
        error_message=None if success else "failed",
    )


def test_percentile_math_empty_and_single_value():
    assert compute_percentile([], 95.0) == 0.0
    assert compute_percentile([42.5], 50.0) == 42.5
    assert compute_percentile([42.5], 95.0) == 42.5
    assert compute_percentile([42.5], 99.0) == 42.5


def test_percentile_math_p50_p95_p99_accuracy():
    # 1..100ms inclusive: linear interpolation rank = p/100 * 99
    # p50 -> idx 49.5 -> 50.5, p95 -> idx 94.05 -> 95.05, p99 -> idx 98.01 -> 99.01
    samples = [_make_probe(i, latency_ms=float(i)) for i in range(1, 101)]
    metrics = compute_service_metrics(samples)
    assert metrics.sample_count == 100
    assert metrics.p50_ms == 50.5
    assert metrics.p95_ms == 95.05
    assert metrics.p99_ms == 99.01
    assert metrics.min_ms == 1.0
    assert metrics.max_ms == 100.0
    assert metrics.uptime_pct == 100.0
    assert metrics.error_rate_pct == 0.0


def test_uptime_and_error_rate_calculation():
    probes = [
        _make_probe(1, latency_ms=20.0, success=True),
        _make_probe(2, latency_ms=30.0, success=False, sla_breached=True, status_code=500),
        _make_probe(3, latency_ms=25.0, success=True),
        _make_probe(4, latency_ms=40.0, success=True),
    ]
    metrics = compute_service_metrics(probes)
    assert metrics.uptime_pct == 75.0
    assert metrics.error_rate_pct == 25.0


def test_health_state_classification_transitions():
    empty_metrics = compute_service_metrics([])
    assert (
        classify_health_state(
            probes_newest_first=[],
            metrics=empty_metrics,
            sla_latency_ms=200.0,
            sla_error_rate_pct=5.0,
            failure_threshold=2,
        )
        == "unknown"
    )

    # Single failure when failure_threshold=2 -> degraded
    single_fail = [_make_probe(1, latency_ms=15.0, success=False, sla_breached=True, status_code=500)]
    assert (
        classify_health_state(
            probes_newest_first=single_fail,
            metrics=compute_service_metrics(single_fail),
            sla_latency_ms=200.0,
            sla_error_rate_pct=5.0,
            failure_threshold=2,
        )
        == "degraded"
    )

    # Two consecutive failures when failure_threshold=2 -> down
    two_fails = [
        _make_probe(2, latency_ms=15.0, success=False, sla_breached=True, status_code=500),
        _make_probe(1, latency_ms=15.0, success=False, sla_breached=True, status_code=500),
    ]
    assert (
        classify_health_state(
            probes_newest_first=two_fails,
            metrics=compute_service_metrics(two_fails),
            sla_latency_ms=200.0,
            sla_error_rate_pct=5.0,
            failure_threshold=2,
        )
        == "down"
    )

    # Slow 200 OK exceeding SLA latency -> degraded
    slow_ok = [_make_probe(3, latency_ms=350.0, success=True, sla_breached=True, status_code=200)]
    assert (
        classify_health_state(
            probes_newest_first=slow_ok,
            metrics=compute_service_metrics(slow_ok),
            sla_latency_ms=200.0,
            sla_error_rate_pct=5.0,
            failure_threshold=1,
        )
        == "degraded"
    )


def test_url_validator_accepts_safe_and_blocks_unsafe_targets():
    assert validate_target_url("https://api.example.com/health") == "https://api.example.com/health"
    assert validate_target_url("http://127.0.0.1:8000/demo-healthy", allow_local_targets=True)

    with pytest.raises(UnsafeTargetURLError):
        validate_target_url("ftp://example.com/file")

    with pytest.raises(UnsafeTargetURLError):
        validate_target_url("http://user:secret@example.com/health")

    with pytest.raises(UnsafeTargetURLError):
        validate_target_url("http://169.254.169.254/latest/meta-data/")

    with pytest.raises(UnsafeTargetURLError):
        validate_target_url("http://127.0.0.1:8000/health", allow_local_targets=False)
