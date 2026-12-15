"""Latency percentile, uptime, error-rate, and health-state calculations."""

from __future__ import annotations

import math
from typing import Sequence

from backend.models import PercentileMetrics, ProbeRunResponse, ServiceHealthState


def compute_percentile(values: Sequence[float], percentile: float) -> float:
    """Compute a percentile (0-100) using linear interpolation (Type 7)."""
    if not values:
        return 0.0
    if not 0.0 <= percentile <= 100.0:
        raise ValueError("Percentile must be between 0 and 100.")

    ordered = sorted(float(v) for v in values)
    n = len(ordered)
    if n == 1:
        return round(ordered[0], 2)

    rank = (percentile / 100.0) * (n - 1)
    lower_idx = math.floor(rank)
    upper_idx = math.ceil(rank)
    if lower_idx == upper_idx:
        return round(ordered[lower_idx], 2)

    fraction = rank - lower_idx
    interpolated = ordered[lower_idx] + fraction * (ordered[upper_idx] - ordered[lower_idx])
    return round(interpolated, 2)


def compute_service_metrics(probes: Sequence[ProbeRunResponse]) -> PercentileMetrics:
    """Aggregate p50/p95/p99 latency, uptime %, and error rate % from probe runs."""
    total = len(probes)
    if total == 0:
        return PercentileMetrics(
            sample_count=0,
            p50_ms=0.0,
            p95_ms=0.0,
            p99_ms=0.0,
            avg_ms=0.0,
            min_ms=0.0,
            max_ms=0.0,
            uptime_pct=100.0,
            error_rate_pct=0.0,
        )

    latencies = [p.latency_ms for p in probes]
    successes = sum(1 for p in probes if p.success)
    failures = total - successes

    uptime_pct = round((successes / total) * 100.0, 2)
    error_rate_pct = round((failures / total) * 100.0, 2)

    return PercentileMetrics(
        sample_count=total,
        p50_ms=compute_percentile(latencies, 50.0),
        p95_ms=compute_percentile(latencies, 95.0),
        p99_ms=compute_percentile(latencies, 99.0),
        avg_ms=round(sum(latencies) / total, 2),
        min_ms=round(min(latencies), 2),
        max_ms=round(max(latencies), 2),
        uptime_pct=uptime_pct,
        error_rate_pct=error_rate_pct,
    )


def count_consecutive_failures(probes_newest_first: Sequence[ProbeRunResponse]) -> int:
    """Count consecutive failed probes starting from the latest probe."""
    count = 0
    for probe in probes_newest_first:
        if not probe.success:
            count += 1
        else:
            break
    return count


def count_consecutive_breaches(probes_newest_first: Sequence[ProbeRunResponse]) -> int:
    """Count consecutive probes that either failed or breached latency SLA."""
    count = 0
    for probe in probes_newest_first:
        if not probe.success or probe.sla_breached:
            count += 1
        else:
            break
    return count


def classify_health_state(
    *,
    probes_newest_first: Sequence[ProbeRunResponse],
    metrics: PercentileMetrics,
    sla_latency_ms: float,
    sla_error_rate_pct: float,
    failure_threshold: int,
) -> ServiceHealthState:
    """Determine up / degraded / down / unknown state from latest probes & SLA."""
    if not probes_newest_first:
        return "unknown"

    latest = probes_newest_first[0]
    consecutive_failures = count_consecutive_failures(probes_newest_first)

    if not latest.success:
        if consecutive_failures >= failure_threshold:
            return "down"
        return "degraded"

    if latest.sla_breached:
        return "degraded"

    if metrics.sample_count >= 5:
        if metrics.error_rate_pct > sla_error_rate_pct or metrics.p95_ms > sla_latency_ms:
            return "degraded"

    return "up"
