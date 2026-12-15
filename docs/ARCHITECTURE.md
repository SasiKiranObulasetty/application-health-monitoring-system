# Architecture — PulseWatch Application Health Monitoring System

## 1. System Overview

PulseWatch is an SRE observability and synthetic probing platform built with **FastAPI**, **SQLite (WAL mode)**, **httpx (async)**, and a **vanilla HTML/CSS/JS operations console**. It continuously validates HTTP endpoints against per-service SLA thresholds (`expected_status`, `sla_latency_ms`, `sla_error_rate_pct`, and `failure_threshold`), computes rolling percentile latencies (`p50`, `p95`, `p99`), and manages an automated incident lifecycle.

## 2. Component Architecture

```mermaid
flowchart LR
    UI["SRE Operations Console<br/>(frontend/index.html + app.js)"] --> API["FastAPI App<br/>(backend/app.py)"]
    API --> Repo["Repository & Validation<br/>(backend/services/repository.py + url_validator.py)"]
    API --> Prober["Async Prober Engine<br/>(backend/services/prober.py / httpx.AsyncClient)"]
    Prober --> Targets["Monitored HTTP Targets<br/>(External URLs, /demo-healthy, /demo-flaky, ASGI Transport)"]
    Prober --> Metrics["SLA & Percentile Calculator<br/>(backend/services/metrics.py)"]
    Prober --> Incidents["Incident State Machine<br/>(backend/services/incidents.py)"]
    Repo --> DB[("SQLite WAL<br/>services / probe_runs / incidents")]
    Incidents --> DB
```

## 3. Data Model (`backend/db.py`)

- **`services`**: Registered endpoints with `method` (`GET`/`HEAD`), `expected_status`, `sla_latency_ms`, `sla_error_rate_pct`, `timeout_sec`, `probe_interval_sec`, `failure_threshold`, `enabled`, `environment`, and `owner_team`.
- **`probe_runs`**: Time-ordered synthetic probe telemetry (`checked_at`, `status_code`, `latency_ms`, `success`, `sla_breached`, `error_message`) with foreign-key cascade delete.
- **`incidents`**: Automated incident timeline (`status`: `open` | `resolved`, `severity`: `warning` | `critical`, `title`, `trigger_reason`, `resolution_note`, `breach_count`, `acknowledged_at`, `acknowledged_by`).

## 4. Health Classification & Incident State Machine

1. **Percentile Calculation (`compute_percentile`)**: Uses linear interpolation (Type 7 quantile) over the rolling window (`ROLLING_WINDOW_SIZE`, default `50`) to compute `p50_ms`, `p95_ms`, and `p99_ms`, alongside `uptime_pct` and `error_rate_pct`.
2. **Health State (`classify_health_state`)**:
   - `unknown`: No probe runs recorded.
   - `down`: Latest probe failed (`success == False`) and consecutive failures >= `failure_threshold`.
   - `degraded`: Latest probe failed below `failure_threshold`, OR latest probe breached `sla_latency_ms`, OR rolling window (>= 5 samples) exceeds `sla_error_rate_pct` or `sla_latency_ms`.
   - `up`: Latest probe succeeded within SLA latency and rolling window satisfies SLA thresholds.
3. **Incident Lifecycle (`evaluate_incident_transition`)**:
   - **Auto-Open**: Opens a single active incident per service when consecutive breaches >= `failure_threshold` (or rolling error rate breaches SLA with >= 2 samples). `critical` for availability failures reaching `failure_threshold`; `warning` for latency SLA breaches.
   - **Deduplicate & Escalate**: Subsequent breaches while an incident is `open` increment `breach_count` and update telemetry without spawning duplicate alerts; severity escalates from `warning` to `critical` if availability fails.
   - **Auto-Resolve**: When a healthy probe passes both expected status and latency SLA, any open incident is automatically transitioned to `resolved` with timestamp and resolution summary.

## 5. Probe Safety & Testability

- **SSRF Validation (`backend/services/url_validator.py`)**: Enforces `http`/`https` schemes, blocks embedded credentials, blocks cloud metadata endpoints (`169.254.169.254`, `metadata.google.internal`), and optionally restricts loopback/private IPs via `ALLOW_LOCAL_TARGETS`.
- **ASGI Transport Injection**: `execute_http_probe` and `probe_service_by_id` accept an optional `httpx.AsyncBaseTransport`, allowing tests to run genuine async `httpx` requests directly against FastAPI ASGI targets without network flakiness.
