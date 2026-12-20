"""Endpoint tests for recovery action detail and incident recovery history."""

from tests.conftest import seed_action, seed_incident


def test_get_existing_recovery_action(client, ddb_resource, dashboard_headers) -> None:
    seed_action(
        ddb_resource,
        action_id="act-001",
        incident_id="inc-001",
        status="SUCCEEDED",
        attempt_number=1,
        message="Opened inventory-a breaker and switched to inventory-b",
    )

    resp = client.get("/api/v1/recovery/actions/act-001", headers=dashboard_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["action_id"] == "act-001"
    assert body["status"] == "SUCCEEDED"
    assert body["attempt_number"] == 1
    assert body["suppression_reason"] is None


def test_get_missing_recovery_action_returns_404(client, dashboard_headers) -> None:
    resp = client.get("/api/v1/recovery/actions/act-missing", headers=dashboard_headers)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
    assert resp.json()["error"]["details"] == {"action_id": "act-missing"}


def test_incident_actions_distinguishes_attempts_failures_and_suppressed_decisions(
    client, ddb_resource, dashboard_headers
) -> None:
    seed_incident(ddb_resource, incident_id="inc-hist", status="RECOVERED")
    seed_action(
        ddb_resource,
        action_id="act-1",
        incident_id="inc-hist",
        status="FAILED",
        attempt_number=1,
        requested_at="2026-12-18T09:01:00Z",
        message="Standby health check timed out",
    )
    seed_action(
        ddb_resource,
        action_id="act-sup",
        incident_id="inc-hist",
        status="REJECTED",
        attempt_number=0,
        requested_at="2026-12-18T09:01:30Z",
        started_at=None,
        completed_at=None,
        message="Action suppressed during active cooldown",
        suppression_reason="ACTION_SKIPPED_COOLDOWN",
    )
    seed_action(
        ddb_resource,
        action_id="act-2",
        incident_id="inc-hist",
        status="REQUESTED",
        attempt_number=2,
        requested_at="2026-12-18T09:02:00Z",
        started_at=None,
        completed_at=None,
        message="Queued retry",
    )
    seed_action(
        ddb_resource,
        action_id="act-3",
        incident_id="inc-hist",
        status="RUNNING",
        attempt_number=3,
        requested_at="2026-12-18T09:02:30Z",
        completed_at=None,
        message="Executing failover",
    )

    page1 = client.get(
        "/api/v1/incidents/inc-hist/actions",
        params={"limit": 2},
        headers=dashboard_headers,
    )
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["incident_id"] == "inc-hist"
    assert [(a["action_id"], a["status"]) for a in body1["actions"]] == [
        ("act-3", "RUNNING"),
        ("act-2", "REQUESTED"),
    ]
    assert body1["next_token"] is not None

    page2 = client.get(
        "/api/v1/incidents/inc-hist/actions",
        params={"limit": 2, "next_token": body1["next_token"]},
        headers=dashboard_headers,
    )
    assert page2.status_code == 200
    body2 = page2.json()
    assert [(a["action_id"], a["status"], a["suppression_reason"]) for a in body2["actions"]] == [
        ("act-sup", "REJECTED", "ACTION_SKIPPED_COOLDOWN"),
        ("act-1", "FAILED", None),
    ]
    assert body2["next_token"] is None


def test_incident_actions_returns_404_when_incident_missing(
    client, dashboard_headers
) -> None:
    resp = client.get(
        "/api/v1/incidents/inc-nope/actions", headers=dashboard_headers
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
