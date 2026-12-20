"""Endpoint tests for GET /api/v1/incidents and GET /api/v1/incidents/{incident_id}."""

from tests.conftest import seed_audit_log, seed_incident


def test_list_incidents_empty(client, dashboard_headers) -> None:
    resp = client.get("/api/v1/incidents", headers=dashboard_headers)
    assert resp.status_code == 200
    assert resp.json() == {"incidents": [], "next_token": None}


def test_get_existing_incident_with_chronological_audit_logs(
    client, ddb_resource, dashboard_headers
) -> None:
    seed_incident(
        ddb_resource,
        incident_id="inc-001",
        status="VERIFYING",
        recovery_action_id="act-001",
        retry_count=1,
    )
    # Seed out of order to prove SK sorting returns chronological timeline.
    seed_audit_log(
        ddb_resource,
        incident_id="inc-001",
        audit_id="audit-002",
        occurred_at="2026-12-18T09:01:05Z",
        operation="VERIFY_RECOVERY",
    )
    seed_audit_log(
        ddb_resource,
        incident_id="inc-001",
        audit_id="audit-001",
        occurred_at="2026-12-18T09:01:02Z",
        operation="UPDATE_INVENTORY_ROUTING",
    )

    resp = client.get("/api/v1/incidents/inc-001", headers=dashboard_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["incident"]["incident_id"] == "inc-001"
    assert body["incident"]["status"] == "VERIFYING"
    assert [log["audit_id"] for log in body["audit_logs"]] == ["audit-001", "audit-002"]
    assert "occurred_at#audit_id" not in body["audit_logs"][0]


def test_get_missing_incident_returns_unified_404(client, dashboard_headers) -> None:
    resp = client.get("/api/v1/incidents/inc-missing", headers=dashboard_headers)
    assert resp.status_code == 404
    err = resp.json()["error"]
    assert err["code"] == "NOT_FOUND"
    assert err["request_id"]
    assert err["details"] == {"incident_id": "inc-missing"}


def test_single_status_filtering_and_pagination(
    client, ddb_resource, dashboard_headers
) -> None:
    for idx in range(5):
        seed_incident(
            ddb_resource,
            incident_id=f"inc-{idx}",
            status="RECOVERING",
            updated_at=f"2026-12-18T09:0{idx}:00Z",
        )
    seed_incident(
        ddb_resource,
        incident_id="inc-other",
        status="RECOVERED",
        updated_at="2026-12-18T09:10:00Z",
    )

    page1 = client.get(
        "/api/v1/incidents",
        params={"status": "RECOVERING", "limit": 2},
        headers=dashboard_headers,
    )
    assert page1.status_code == 200
    data1 = page1.json()
    assert [i["incident_id"] for i in data1["incidents"]] == ["inc-4", "inc-3"]
    assert data1["next_token"] is not None

    page2 = client.get(
        "/api/v1/incidents",
        params={"status": "RECOVERING", "limit": 2, "next_token": data1["next_token"]},
        headers=dashboard_headers,
    )
    data2 = page2.json()
    assert [i["incident_id"] for i in data2["incidents"]] == ["inc-2", "inc-1"]
    assert data2["next_token"] is not None

    page3 = client.get(
        "/api/v1/incidents",
        params={"status": "RECOVERING", "limit": 2, "next_token": data2["next_token"]},
        headers=dashboard_headers,
    )
    data3 = page3.json()
    assert [i["incident_id"] for i in data3["incidents"]] == ["inc-0"]
    assert data3["next_token"] is None


def test_unfiltered_multi_status_pagination_has_no_skips_or_duplicates(
    client, ddb_resource, dashboard_headers
) -> None:
    expected = [
        ("inc-a", "DETECTED", "2026-12-18T09:05:00Z"),
        ("inc-b", "RECOVERING", "2026-12-18T09:04:00Z"),
        ("inc-c", "RECOVERED", "2026-12-18T09:03:00Z"),
        ("inc-d", "DETECTED", "2026-12-18T09:02:00Z"),
        ("inc-e", "RECOVERY_FAILED", "2026-12-18T09:01:00Z"),
    ]
    for inc_id, status, updated_at in expected:
        seed_incident(
            ddb_resource,
            incident_id=inc_id,
            status=status,
            updated_at=updated_at,
        )

    collected: list[str] = []
    token = None
    for _ in range(5):
        params = {"limit": 2}
        if token is not None:
            params["next_token"] = token
        resp = client.get("/api/v1/incidents", params=params, headers=dashboard_headers)
        assert resp.status_code == 200
        body = resp.json()
        collected.extend(item["incident_id"] for item in body["incidents"])
        token = body["next_token"]
        if token is None:
            break

    assert token is None
    assert len(collected) == len(expected)
    assert set(collected) == {item[0] for item in expected}


def test_root_service_and_severity_filters_apply_to_bounded_results(
    client, ddb_resource, dashboard_headers
) -> None:
    seed_incident(
        ddb_resource,
        incident_id="inc-inv-crit",
        root_service="inventory-a",
        severity="CRITICAL",
        status="RECOVERING",
    )
    seed_incident(
        ddb_resource,
        incident_id="inc-inv-low",
        root_service="inventory-a",
        severity="LOW",
        status="RECOVERING",
    )
    seed_incident(
        ddb_resource,
        incident_id="inc-pay-crit",
        root_service="payment-service",
        severity="CRITICAL",
        status="RECOVERING",
    )

    resp = client.get(
        "/api/v1/incidents",
        params={"status": "RECOVERING", "root_service": "inventory-a", "severity": "CRITICAL"},
        headers=dashboard_headers,
    )
    assert resp.status_code == 200
    assert [i["incident_id"] for i in resp.json()["incidents"]] == ["inc-inv-crit"]


def test_invalid_or_mismatched_pagination_token_returns_400(
    client, ddb_resource, dashboard_headers
) -> None:
    bad = client.get(
        "/api/v1/incidents",
        params={"next_token": "not-valid-base64!"},
        headers=dashboard_headers,
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "BAD_REQUEST"

    # Obtain a real token for status=RECOVERING and replay it for status=RECOVERED.
    for idx in range(3):
        seed_incident(
            ddb_resource,
            incident_id=f"inc-m-{idx}",
            status="RECOVERING",
            updated_at=f"2026-12-18T09:0{idx}:00Z",
        )
    page1 = client.get(
        "/api/v1/incidents",
        params={"status": "RECOVERING", "limit": 1},
        headers=dashboard_headers,
    )
    token = page1.json()["next_token"]
    assert token is not None

    mismatch = client.get(
        "/api/v1/incidents",
        params={"status": "RECOVERED", "next_token": token},
        headers=dashboard_headers,
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["code"] == "BAD_REQUEST"


def test_invalid_query_params_and_identifier_formats_return_unified_errors(
    client, dashboard_headers
) -> None:
    bad_limit = client.get(
        "/api/v1/incidents", params={"limit": 500}, headers=dashboard_headers
    )
    assert bad_limit.status_code == 422
    assert bad_limit.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "detail" not in bad_limit.json()

    bad_status = client.get(
        "/api/v1/incidents", params={"status": "UNKNOWN_STATE"}, headers=dashboard_headers
    )
    assert bad_status.status_code == 422
    assert bad_status.json()["error"]["code"] == "VALIDATION_ERROR"

    bad_id = client.get("/api/v1/incidents/bad$id!", headers=dashboard_headers)
    assert bad_id.status_code == 400
    assert bad_id.json()["error"]["code"] == "BAD_REQUEST"
