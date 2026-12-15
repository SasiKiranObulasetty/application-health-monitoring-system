# PulseWatch — Application Health Monitoring System

An SRE / DevOps synthetic monitoring and incident-management platform built with **FastAPI**, **SQLite**, **httpx (async)**, and a responsive **operations dashboard**.

## Overview & Problem

Web services rarely fail loudly at the exact moment a team is watching dashboards. Silent `5xx` regressions, connection timeouts, and tail-latency (`p95`/`p99`) spikes erode user experience and breach SLAs before owners notice. **PulseWatch** solves this by registering monitored HTTP endpoints with explicit SLA thresholds, executing concurrent async `httpx` health probes, calculating rolling latency percentiles and uptime metrics, and automatically opening and resolving incident alerts as services degrade or recover.

## Motivation & Objectives

- **Proactive SLA Visibility**: Track both hard availability (`status_code == expected_status`) and soft latency degradation (`latency_ms > sla_latency_ms`).
- **Accurate Tail-Latency Telemetry**: Compute rolling `p50`, `p95`, and `p99` response times, uptime percentage, and error rates per service.
- **Zero-Noise Incident Lifecycle**: Automatically open deduplicated incidents upon SLA breach, increment breach counters during ongoing outages, and auto-resolve incidents upon verified healthy recovery.
- **Test-Ready Local Verification**: Expose `/demo-healthy` and `/demo-flaky` endpoints alongside ASGI transport injection so real async `httpx` probing can be verified locally and in automated CI tests.

## Key Features

- **Endpoint & SLA Registry (`POST/GET/PATCH/DELETE /api/services`)**: Configure target URL, HTTP method (`GET`/`HEAD`), expected status code, SLA latency (ms), SLA error-rate threshold (%), failure threshold hysteresis, probe timeout, environment, and owner team.
- **SSRF-Aware Target Validation**: Enforces `http`/`https` schemes, blocks embedded credentials and cloud metadata hosts (`169.254.169.254`, `metadata.google.internal`), and optionally restricts private/loopback targets via `ALLOW_LOCAL_TARGETS`.
- **Async HTTP Probing Engine (`httpx.AsyncClient`)**: Measures wall-clock latency in milliseconds, handles timeouts and connection errors gracefully, supports concurrent fleet sweeps (`POST /api/probes/run-all`) bounded by `MAX_CONCURRENT_PROBES`, and supports `httpx.AsyncBaseTransport` injection for ASGI tests.
- **Percentile & Uptime Analytics**: Linear-interpolation `p50`, `p95`, `p99`, average/min/max latency, uptime %, error rate %, and service classification (`up`, `degraded`, `down`, `unknown`).
- **Automated Incident State Machine**: Auto-opens `warning` (latency/error-rate SLA) or `critical` (availability outage) incidents, prevents duplicate open alerts, supports operator acknowledgement (`POST /api/incidents/{id}/acknowledge`) and manual resolution (`POST /api/incidents/{id}/resolve`), and auto-resolves open incidents when a healthy recovery probe passes.
- **SRE Operations Console (`/`)**: Dark-mode responsive UI featuring fleet KPI cards, filterable Service Status Board, visual probe history strips, P50/P95/P99 inspection modal, Incident & Alert Timeline, and one-click demo endpoint seeding (`POST /api/demo/seed`).

## Tech Stack

- **Backend**: Python, FastAPI, Pydantic v2, `httpx` (async), Uvicorn
- **Storage**: SQLite (`sqlite3` with foreign keys and WAL journal mode)
- **Frontend**: Vanilla HTML5, CSS3, ES6+ Fetch API (served at `/` via FastAPI)
- **Testing**: `pytest` with `FastAPI TestClient` and `httpx.ASGITransport`
- **Deployment**: Docker, Docker Compose, Render Blueprint (`deploy/`)

## Architecture

```mermaid
flowchart LR
    UI["SRE Operations Console (/)"] --> API["FastAPI REST & Static Server"]
    API --> Val["Pydantic + SSRF URL Validator"]
    API --> Prober["Async httpx Prober Engine"]
    Prober --> Targets["Monitored Endpoints & /demo-healthy, /demo-flaky"]
    Prober --> Metrics["p50 / p95 / p99 & Health Classifier"]
    Prober --> Incidents["Incident Auto-Open / Auto-Resolve Engine"]
    API --> DB[("SQLite (WAL Mode)")]
    Prober --> DB
    Incidents --> DB
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for detailed schema, state-machine rules, and design notes.

## Directory Structure

```text
Application_Health_Monitoring_System/
├── backend/
│   ├── __init__.py
│   ├── app.py                  # FastAPI app, lifespan, API routes, /demo-* targets, static mount
│   ├── config.py               # Environment-based configuration
│   ├── db.py                   # SQLite schema initialization and connection manager
│   ├── models.py               # Pydantic v2 request/response schemas
│   └── services/
│       ├── __init__.py
│       ├── incidents.py        # Incident state machine (auto-open, deduplicate, auto-resolve)
│       ├── metrics.py          # Percentile math (p50/p95/p99), uptime %, health classification
│       ├── prober.py           # Async httpx probe executor & concurrent sweep runner
│       ├── repository.py       # Parameterized SQLite CRUD & overview aggregations
│       ├── seed.py             # Demo endpoint seeder reading data/seed_services.json
│       └── url_validator.py    # SSRF-aware HTTP(S) target validation
├── data/
│   └── seed_services.json      # Clean demo service definitions (zero PII)
├── deploy/
│   ├── .env.example            # Sample environment configuration
│   ├── Dockerfile              # Container image definition
│   ├── docker-compose.yml      # Local multi-restart compose setup
│   └── render.yaml             # Render web service blueprint
├── docs/
│   └── ARCHITECTURE.md         # Detailed system design & state transitions
├── frontend/
│   ├── app.js                  # Interactive dashboard wiring to all /api/* endpoints
│   ├── index.html              # Service Status Board, KPIs, Modals, Incident Timeline
│   └── styles.css              # Responsive dark-slate SRE UI styling
├── tests/
│   ├── conftest.py             # Isolated tmp_path SQLite DB & TestClient fixtures
│   ├── test_api_integration.py # API CRUD, demo targets, sweep, overview & incident tests
│   ├── test_metrics_and_validation.py # Percentile math, uptime/error rate, URL safety tests
│   └── test_probes_and_incidents.py   # Live async httpx probes (200/500/slow) & incident lifecycle
├── .gitignore
├── README.md
└── requirements.txt
```

## Prerequisites & Setup

- Python 3.11+
- Virtual environment with dependencies installed:

```bash
python -m venv .venv
# Activate virtual environment (Windows PowerShell: .venv\Scripts\Activate.ps1 | Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt
```

## Environment Variables

Copy `deploy/.env.example` if customizing runtime behavior:

| Variable | Default | Description |
| :--- | :--- | :--- |
| `APP_NAME` | `PulseWatch Application Health Monitor` | Application title exposed in OpenAPI metadata |
| `APP_ENV` | `development` | Runtime environment label |
| `HEALTH_MONITOR_DB_PATH` | `data/health_monitor.db` | SQLite database file path |
| `PROBE_TIMEOUT_SECONDS` | `5.0` | Default probe timeout fallback |
| `MAX_CONCURRENT_PROBES` | `10` | Max concurrent async probes during fleet sweep |
| `ALLOW_LOCAL_TARGETS` | `true` | Permit probing `localhost`/loopback/private IPs |
| `SEED_DEMO_DATA` | `false` | Seed demo targets automatically on startup |
| `ROLLING_WINDOW_SIZE` | `50` | Number of recent probes used for percentile & SLA metrics |

## Verified Run & Test Commands

### Run the Application

```bash
uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
```

Then open `http://127.0.0.1:8000/` in a browser and click **Load Demo Targets** to seed local `/demo-healthy` and `/demo-flaky` services and execute an initial probe sweep.

### Run Automated Tests

Executed from the project root directory:

```bash
python -m pytest tests -v
```

**Verified Test Results (observed locally)**:
- **14 passed, 0 failed** (`tests/test_api_integration.py`, `tests/test_metrics_and_validation.py`, `tests/test_probes_and_incidents.py`).
- Covers percentile math (`p50`/`p95`/`p99`), uptime/error-rate calculations, SSRF URL validation, live async `httpx` probes via `ASGITransport` against `200`, `500`, and simulated slow endpoints, timeout handling, incident auto-open/deduplication/auto-resolve, full REST CRUD, and frontend serving.

## Deployment (`deploy/`)

Production deployment definitions are provided in `deploy/`:
- `deploy/Dockerfile`: Python 3.12 slim image running `uvicorn backend.app:app` with a `/health` container check.
- `deploy/docker-compose.yml`: Persistent volume mount for `/app/data` and environment file loading.
- `deploy/render.yaml`: Render Blueprint configuration with `/health` health check path.

*Note*: Docker daemon is not installed on the local Windows workstation, so container image builds (`docker build` / `docker compose up`) were not executed locally; the deployment manifests are ready for container environments.

## Limitations

- **On-Demand & UI-Polled Probing**: Probes are triggered via API (`POST /api/services/{id}/probe`, `POST /api/probes/run-all`) or the UI's optional 15-second auto-refresh rather than an external distributed scheduler/worker queue.
- **Single-Node Storage**: SQLite with WAL mode is ideal for single-instance deployments and lightweight SRE teams; multi-region distributed probing would replace SQLite with PostgreSQL/TimescaleDB and worker queues.
- **No Built-In Auth / RBAC**: Designed as an internal/local SRE console; place behind an authentication proxy (e.g., OAuth2 Proxy / API Gateway) when exposing publicly.
