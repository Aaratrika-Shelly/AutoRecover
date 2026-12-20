"""Authentication, authorization, unified error envelope, and Mangum tests."""

from unittest.mock import patch

from botocore.exceptions import ClientError
from fastapi import Depends
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.middleware.auth import require_operator_auth
from tests.conftest import DASHBOARD_KEY, OPERATOR_KEY


def test_missing_or_invalid_api_key_returns_401_envelope(client) -> None:
    missing = client.get("/api/v1/incidents")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "UNAUTHORIZED"
    assert "detail" not in missing.json()

    wrong = client.get(
        "/api/v1/incidents",
        headers={"X-Dashboard-API-Key": "wrong-key"},
    )
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "UNAUTHORIZED"


def test_auth_fails_closed_when_keys_are_unconfigured(ddb_resource) -> None:
    app = create_app(
        settings=Settings(dashboard_api_key="", operator_api_key=""),
        dynamodb_resource=ddb_resource,
    )
    unconfigured_client = TestClient(app)
    resp = unconfigured_client.get(
        "/api/v1/incidents",
        headers={"X-Dashboard-API-Key": ""},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"


def test_operator_key_allowed_on_reads_and_dashboard_key_forbidden_on_operator_route(
    ddb_resource,
) -> None:
    app = create_app(
        settings=Settings(
            dashboard_api_key=DASHBOARD_KEY,
            operator_api_key=OPERATOR_KEY,
        ),
        dynamodb_resource=ddb_resource,
    )

    @app.post("/api/v1/_test/operator", dependencies=[Depends(require_operator_auth)])
    def _op_probe() -> dict:
        return {"ok": True}

    tc = TestClient(app)

    # Operator key can read dashboard endpoints.
    assert (
        tc.get(
            "/api/v1/incidents",
            headers={"X-Operator-API-Key": OPERATOR_KEY},
        ).status_code
        == 200
    )

    # Dashboard key is rejected with 403 on operator-only endpoints.
    denied = tc.post(
        "/api/v1/_test/operator",
        headers={"X-Dashboard-API-Key": DASHBOARD_KEY},
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "FORBIDDEN"

    # Missing key is rejected with 401.
    unauth = tc.post("/api/v1/_test/operator")
    assert unauth.status_code == 401

    # Operator key succeeds.
    allowed = tc.post(
        "/api/v1/_test/operator",
        headers={"X-Operator-API-Key": OPERATOR_KEY},
    )
    assert allowed.status_code == 200
    assert allowed.json() == {"ok": True}


def test_dynamodb_failure_returns_unified_503_without_internal_details(
    ddb_resource, api_settings, dashboard_headers
) -> None:
    app = create_app(settings=api_settings, dynamodb_resource=ddb_resource)
    tc = TestClient(app)

    with patch.object(
        app.state.incident_repository._incidents_table,
        "get_item",
        side_effect=ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "secret-internal-msg"}},
            "GetItem",
        ),
    ):
        resp = tc.get("/api/v1/incidents/inc-err", headers=dashboard_headers)

    assert resp.status_code == 503
    body = resp.json()
    assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "secret-internal-msg" not in str(body)


def test_post_recovery_actions_enforces_operator_auth_and_validation_errors(
    client, dashboard_headers, operator_headers
) -> None:
    unauth = client.post("/api/v1/recovery/actions", json={"incident_id": "inc-001"})
    assert unauth.status_code == 401
    assert unauth.json()["error"]["code"] == "UNAUTHORIZED"

    forbidden = client.post(
        "/api/v1/recovery/actions",
        json={"incident_id": "inc-001"},
        headers=dashboard_headers,
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "FORBIDDEN"

    invalid = client.post(
        "/api/v1/recovery/actions",
        json={"incident_id": "inc-001"},
        headers=operator_headers,
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "detail" not in invalid.json()


def test_request_id_header_propagated(client, dashboard_headers) -> None:
    resp = client.get(
        "/api/v1/incidents/inc-missing",
        headers={**dashboard_headers, "X-Request-ID": "req-custom-42"},
    )
    assert resp.status_code == 404
    assert resp.headers["X-Request-ID"] == "req-custom-42"
    assert resp.json()["error"]["request_id"] == "req-custom-42"
