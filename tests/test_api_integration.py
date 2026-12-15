"""FastAPI integration tests for API endpoints, demo targets, incidents, and frontend serving."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_frontend_and_health_endpoints(client: TestClient):
    home = client.get("/")
    assert home.status_code == 200
    assert "PulseWatch" in home.text

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"


def test_demo_healthy_and_demo_flaky_modes(client: TestClient):
    ok_resp = client.get("/demo-healthy")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "healthy"

    flaky_ok = client.get("/demo-flaky?mode=ok")
    assert flaky_ok.status_code == 200

    flaky_fail = client.get("/demo-flaky?mode=fail")
    assert flaky_fail.status_code == 500

    flaky_slow = client.get("/demo-flaky?mode=slow&delay_ms=30")
    assert flaky_slow.status_code == 200
    assert flaky_slow.json()["simulated_delay_ms"] == 30

    # Auto mode cycles through ok, ok, slow, fail
    statuses = [client.get("/demo-flaky").status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 500]


def test_service_crud_and_validation_errors(client: TestClient):
    # Invalid scheme rejected with 422
    bad_resp = client.post(
        "/api/services",
        json={"name": "Invalid", "url": "ftp://example.com/health"},
    )
    assert bad_resp.status_code == 422

    # Create valid service
    create_resp = client.post(
        "/api/services",
        json={
            "name": "Orders API",
            "url": "http://testserver/demo-healthy",
            "sla_latency_ms": 300.0,
            "sla_error_rate_pct": 5.0,
            "failure_threshold": 1,
        },
    )
    assert create_resp.status_code == 201
    svc_id = create_resp.json()["id"]

    # Duplicate name returns 409
    dup_resp = client.post(
        "/api/services",
        json={"name": "Orders API", "url": "http://testserver/demo-healthy"},
    )
    assert dup_resp.status_code == 409

    # Patch SLA threshold
    patch_resp = client.patch(
        f"/api/services/{svc_id}",
        json={"sla_latency_ms": 150.0, "environment": "staging"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["sla_latency_ms"] == 150.0
    assert patch_resp.json()["environment"] == "staging"

    # Detail & delete
    detail_resp = client.get(f"/api/services/{svc_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["service"]["id"] == svc_id

    del_resp = client.delete(f"/api/services/{svc_id}")
    assert del_resp.status_code == 204

    missing_resp = client.get(f"/api/services/{svc_id}")
    assert missing_resp.status_code == 404


def test_probe_sweep_overview_and_incident_ack_resolve(client: TestClient):
    s1 = client.post(
        "/api/services",
        json={
            "name": "Edge OK",
            "url": "http://testserver/demo-healthy",
            "sla_latency_ms": 400.0,
            "failure_threshold": 1,
        },
    ).json()
    s2 = client.post(
        "/api/services",
        json={
            "name": "Edge Down",
            "url": "http://testserver/demo-flaky?mode=fail",
            "sla_latency_ms": 400.0,
            "failure_threshold": 1,
        },
    ).json()

    sweep_resp = client.post("/api/probes/run-all")
    assert sweep_resp.status_code == 200
    sweep = sweep_resp.json()
    assert sweep["probed_count"] == 2
    assert sweep["up_count"] == 1
    assert sweep["down_count"] == 1

    overview = client.get("/api/overview").json()
    assert overview["total_services"] == 2
    assert overview["up_count"] == 1
    assert overview["down_count"] == 1
    assert overview["open_incidents"] == 1
    assert overview["total_probes_recorded"] == 2

    # Check probes endpoint
    probes = client.get(f"/api/services/{s1['id']}/probes").json()
    assert len(probes) == 1
    assert probes[0]["status_code"] == 200

    # Acknowledge and manually resolve incident on s2
    incidents = client.get("/api/incidents?status=open").json()
    assert len(incidents) == 1
    inc_id = incidents[0]["id"]
    assert incidents[0]["service_id"] == s2["id"]

    ack_resp = client.post(
        f"/api/incidents/{inc_id}/acknowledge",
        json={"acknowledged_by": "sre-lead"},
    )
    assert ack_resp.status_code == 200
    assert ack_resp.json()["acknowledged_by"] == "sre-lead"

    res_resp = client.post(
        f"/api/incidents/{inc_id}/resolve",
        json={"resolution_note": "Rolled back faulty deployment."},
    )
    assert res_resp.status_code == 200
    assert res_resp.json()["status"] == "resolved"

    # Re-resolving returns 400
    again_resp = client.post(
        f"/api/incidents/{inc_id}/resolve",
        json={"resolution_note": "Already closed"},
    )
    assert again_resp.status_code == 400


def test_demo_seed_endpoint(client: TestClient):
    seed_resp = client.post("/api/demo/seed")
    assert seed_resp.status_code == 201
    created = seed_resp.json()
    assert len(created) == 3

    # Calling seed again is idempotent (creates 0 duplicates)
    second_resp = client.post("/api/demo/seed")
    assert second_resp.status_code == 201
    assert second_resp.json() == []


def test_disabled_service_skipped_in_sweep_and_not_found_guards(client: TestClient):
    created = client.post(
        "/api/services",
        json={
            "name": "Paused Service",
            "url": "http://testserver/demo-healthy",
            "enabled": False,
        },
    ).json()

    sweep = client.post("/api/probes/run-all").json()
    assert sweep["probed_count"] == 0

    filtered = client.get("/api/services?health=unknown").json()
    assert len(filtered) == 1
    assert filtered[0]["id"] == created["id"]

    assert client.post("/api/services/9999/probe").status_code == 404
    assert (
        client.post("/api/incidents/9999/acknowledge", json={"acknowledged_by": "sre"}).status_code
        == 404
    )
