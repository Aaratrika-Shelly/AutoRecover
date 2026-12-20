"""Tests for health, services, dependency graph, routing, metrics, simulations, and POST recovery actions."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
import sys
from typing import Any
from unittest.mock import patch

import boto3
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import seed_incident, seed_routing_config


class FakeLambdaClient:
    """Captures async RecoveryWorker invocations and simulates standby health checks."""

    def __init__(self, *, healthy_standby: bool = True) -> None:
        self.healthy_standby = healthy_standby
        self.invocations: list[dict[str, Any]] = []

    def invoke(
        self,
        *,
        FunctionName: str,
        InvocationType: str,
        Payload: bytes,
    ) -> dict[str, Any]:
        decoded = json.loads(Payload.decode("utf-8"))
        self.invocations.append(
            {
                "FunctionName": FunctionName,
                "InvocationType": InvocationType,
                "Payload": decoded,
            }
        )
        if decoded.get("operation") == "health_check":
            target = "inventory-b" if "inventory-b" in FunctionName else "inventory-a"
            body = (
                {
                    "status_code": 200,
                    "body": {
                        "status": "healthy",
                        "service": target,
                        "timestamp": "2026-12-20T18:00:00Z",
                    },
                }
                if self.healthy_standby
                else {
                    "status_code": 503,
                    "body": {"error": {"code": "SERVICE_UNAVAILABLE"}},
                }
            )
            return {"Payload": io.BytesIO(json.dumps(body).encode("utf-8"))}
        return {"StatusCode": 202}


def test_health_services_topology_and_routing_endpoints(
    client, ddb_resource, dashboard_headers
) -> None:
    seed_routing_config(ddb_resource, active_inventory="inventory-a", standby_inventory="inventory-b")
    seed_incident(
        ddb_resource,
        incident_id="inc-svc-1",
        root_service="inventory-a",
        failure_type="HIGH_ERROR_RATE",
        severity="CRITICAL",
        status="RECOVERING",
    )

    health = client.get("/api/v1/health", headers=dashboard_headers)
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"
    assert health.json()["service"] == "autorecover-api"

    services = client.get("/api/v1/services", headers=dashboard_headers)
    assert services.status_code == 200
    svc_map = {s["id"]: s for s in services.json()["services"]}
    assert svc_map["inventory-a"]["health"] == "unhealthy"
    assert svc_map["inventory-b"]["health"] == "healthy"
    assert svc_map["order-service"]["health"] == "degraded"
    assert svc_map["inventory-router"]["health"] == "degraded"

    graph = client.get("/api/v1/dependency-graph", headers=dashboard_headers)
    assert graph.status_code == 200
    edges = graph.json()["edges"]
    routes = {e["target"]: e["metadata"] for e in edges if e["relationship"] == "routes_to"}
    assert routes["inventory-a"]["active"] is True
    assert routes["inventory-b"]["active"] is False

    routing = client.get("/api/v1/routing/inventory", headers=dashboard_headers)
    assert routing.status_code == 200
    assert routing.json()["active_inventory"] == "inventory-a"
    assert routing.json()["standby_inventory"] == "inventory-b"


def test_routing_inventory_missing_returns_404(client, dashboard_headers) -> None:
    resp = client.get("/api/v1/routing/inventory", headers=dashboard_headers)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_metrics_and_simulation_endpoints(
    client, ddb_resource, dashboard_headers, operator_headers
) -> None:
    ddb_resource.Table("autorecover-evaluation-runs").put_item(
        Item={
            "run_id": "run-baseline-001",
            "mode": "BASELINE",
            "status": "COMPLETED",
            "started_at": "2026-12-18T08:50:00Z",
            "completed_at": "2026-12-18T08:55:00Z",
            "checkout_success_rate": Decimal("0.42"),
            "failed_orders": 116,
            "p95_latency_ms": Decimal("2850.0"),
        }
    )

    with patch.object(
        client.app.state.evaluation_repository._runs_table,
        "scan",
        side_effect=AssertionError("Table scan must never be called on evaluation runs"),
    ):
        all_metrics = client.get("/api/v1/metrics", headers=dashboard_headers)
        assert all_metrics.status_code == 200
        assert len(all_metrics.json()["runs"]) == 1
        assert all_metrics.json()["runs"][0]["checkout_success_rate"] == 0.42

        by_id = client.get("/api/v1/metrics?run_id=run-baseline-001", headers=dashboard_headers)
        assert by_id.status_code == 200
        assert by_id.json()["runs"][0]["run_id"] == "run-baseline-001"

    missing = client.get("/api/v1/metrics?run_id=run-missing", headers=dashboard_headers)
    assert missing.status_code == 404

    # Simulation requires operator key
    denied = client.post(
        "/api/v1/simulations/flash-sale",
        json={"mode": "AUTORECOVER", "requests_per_second": 40, "duration_seconds": 60},
        headers=dashboard_headers,
    )
    assert denied.status_code == 403

    started = client.post(
        "/api/v1/simulations/flash-sale",
        json={"mode": "AUTORECOVER", "requests_per_second": 40, "duration_seconds": 60},
        headers=operator_headers,
    )
    assert started.status_code == 202
    run_id = started.json()["run_id"]
    assert started.json()["status"] == "STARTED"

    # Concurrent second simulation rejected cleanly
    conflict = client.post(
        "/api/v1/simulations/flash-sale",
        json={"mode": "AUTORECOVER", "requests_per_second": 40, "duration_seconds": 60},
        headers=operator_headers,
    )
    assert conflict.status_code == 409

    status_resp = client.get("/api/v1/simulations/flash-sale", headers=dashboard_headers)
    assert status_resp.status_code == 200
    assert status_resp.json()["run_id"] == run_id

    stopped = client.post(
        "/api/v1/simulations/flash-sale/stop",
        json={"run_id": run_id},
        headers=operator_headers,
    )
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "STOPPED"


def test_post_recovery_actions_executes_guardrailed_dispatch_and_idempotency(
    ddb_resource, api_settings, operator_headers, dashboard_headers
) -> None:
    seed_routing_config(ddb_resource, active_inventory="inventory-a", standby_inventory="inventory-b")
    seed_incident(
        ddb_resource,
        incident_id="inc-op-1",
        root_service="inventory-a",
        failure_type="HIGH_LATENCY",
        severity="HIGH",
        status="DIAGNOSING",
    )
    fake_lambda = FakeLambdaClient(healthy_standby=True)
    app = create_app(
        settings=api_settings,
        dynamodb_resource=ddb_resource,
        dynamodb_client=boto3.client("dynamodb", region_name="us-east-1"),
        lambda_client=fake_lambda,
    )
    tc = TestClient(app)

    payload = {
        "incident_id": "inc-op-1",
        "action_type": "INVENTORY_FAILOVER",
        "target_service": "inventory-b",
        "idempotency_key": "inc-op-1:manual-1",
    }
    resp = tc.post("/api/v1/recovery/actions", json=payload, headers=operator_headers)
    assert resp.status_code == 202
    body = resp.json()
    assert body["incident_id"] == "inc-op-1"
    assert body["status"] == "REQUESTED"
    action_id = body["action_id"]

    # Verified health check + async dispatch to RecoveryWorkerFunction
    assert len(fake_lambda.invocations) == 2
    assert fake_lambda.invocations[0]["Payload"] == {"operation": "health_check"}
    async_call = fake_lambda.invocations[1]
    assert async_call["FunctionName"] == api_settings.recovery_worker_function
    assert async_call["InvocationType"] == "Event"
    assert async_call["Payload"]["action_id"] == action_id

    # Audit log recorded operator request
    detail = tc.get("/api/v1/incidents/inc-op-1", headers=dashboard_headers)
    assert detail.status_code == 200
    assert any(
        log["operation"] == "OPERATOR_RECOVERY_REQUESTED" and log["actor"] == "operator"
        for log in detail.json()["audit_logs"]
    )

    # Idempotent replay returns same action without re-invoking RecoveryWorker
    replay = tc.post("/api/v1/recovery/actions", json=payload, headers=operator_headers)
    assert replay.status_code == 202
    assert replay.json()["action_id"] == action_id
    assert len(fake_lambda.invocations) == 2

    # Reusing idempotency_key with different target raises 409 IDEMPOTENCY_CONFLICT
    mismatch = tc.post(
        "/api/v1/recovery/actions",
        json={**payload, "target_service": "inventory-a"},
        headers=operator_headers,
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_post_recovery_actions_enforces_cooldown_and_unhealthy_standby_guardrails(
    ddb_resource, api_settings, operator_headers
) -> None:
    future_cooldown = (datetime.now(timezone.utc) + timedelta(seconds=120)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    seed_routing_config(
        ddb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
        cooldown_until=future_cooldown,
    )
    seed_incident(
        ddb_resource,
        incident_id="inc-cd-1",
        root_service="inventory-a",
        failure_type="HIGH_LATENCY",
        severity="HIGH",
        status="DIAGNOSING",
    )
    fake_lambda = FakeLambdaClient(healthy_standby=True)
    app = create_app(
        settings=api_settings,
        dynamodb_resource=ddb_resource,
        dynamodb_client=boto3.client("dynamodb", region_name="us-east-1"),
        lambda_client=fake_lambda,
    )
    tc = TestClient(app)

    cooldown_resp = tc.post(
        "/api/v1/recovery/actions",
        json={
            "incident_id": "inc-cd-1",
            "action_type": "INVENTORY_FAILOVER",
            "target_service": "inventory-b",
            "idempotency_key": "inc-cd-1:manual-1",
        },
        headers=operator_headers,
    )
    assert cooldown_resp.status_code == 409
    assert cooldown_resp.json()["error"]["code"] == "STATE_CONFLICT"
    assert cooldown_resp.json()["error"]["details"]["suppression_reason"] == "ACTION_SKIPPED_COOLDOWN"
    assert not any(
        inv["InvocationType"] == "Event" for inv in fake_lambda.invocations
    )

    # Now clear cooldown, but mark standby unhealthy -> blocked by ACTION_SKIPPED_STANDBY_UNAVAILABLE
    seed_routing_config(
        ddb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
        cooldown_until=None,
    )
    unhealthy_lambda = FakeLambdaClient(healthy_standby=False)
    app2 = create_app(
        settings=api_settings,
        dynamodb_resource=ddb_resource,
        dynamodb_client=boto3.client("dynamodb", region_name="us-east-1"),
        lambda_client=unhealthy_lambda,
    )
    tc2 = TestClient(app2)
    standby_resp = tc2.post(
        "/api/v1/recovery/actions",
        json={
            "incident_id": "inc-cd-1",
            "action_type": "INVENTORY_FAILOVER",
            "target_service": "inventory-b",
            "idempotency_key": "inc-cd-1:manual-2",
        },
        headers=operator_headers,
    )
    assert standby_resp.status_code == 409
    assert (
        standby_resp.json()["error"]["details"]["suppression_reason"]
        == "ACTION_SKIPPED_STANDBY_UNAVAILABLE"
    )
    assert not any(
        inv["InvocationType"] == "Event" for inv in unhealthy_lambda.invocations
    )


def test_api_sam_entrypoint_imports_cleanly() -> None:
    cp_root = Path(__file__).resolve().parents[2]
    if str(cp_root) not in sys.path:
        sys.path.insert(0, str(cp_root))
    import api_lambda  # noqa: WPS433

    assert callable(api_lambda.lambda_handler)
