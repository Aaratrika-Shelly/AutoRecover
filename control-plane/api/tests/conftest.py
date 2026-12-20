"""Shared pytest fixtures using moto DynamoDB and FastAPI TestClient."""

from pathlib import Path
import sys
from typing import Any

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws
import pytest

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.config import Settings
from app.main import create_app

DASHBOARD_KEY = "test-dashboard-key"
OPERATOR_KEY = "test-operator-key"


def seed_incident(
    ddb_resource: Any,
    *,
    incident_id: str,
    root_service: str = "inventory-a",
    failure_type: str = "HIGH_LATENCY",
    severity: str = "HIGH",
    status: str = "DETECTED",
    blast_radius: list[str] | None = None,
    recovery_action_id: str | None = None,
    retry_count: int = 0,
    summary: str = "Simulated latency incident",
    detected_at: str = "2026-12-18T09:00:00Z",
    updated_at: str = "2026-12-18T09:00:00Z",
    resolved_at: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "incident_id": incident_id,
        "root_service": root_service,
        "failure_type": failure_type,
        "severity": severity,
        "status": status,
        "blast_radius": blast_radius if blast_radius is not None else ["inventory-router", "order-service"],
        "recovery_action_id": recovery_action_id,
        "retry_count": retry_count,
        "summary": summary,
        "detected_at": detected_at,
        "updated_at": updated_at,
        "resolved_at": resolved_at,
    }
    ddb_resource.Table("autorecover-incidents").put_item(Item=item)
    return item


def seed_audit_log(
    ddb_resource: Any,
    *,
    incident_id: str,
    audit_id: str,
    occurred_at: str,
    operation: str = "UPDATE_INVENTORY_ROUTING",
    outcome: str = "SUCCEEDED",
    actor: str = "recovery-worker",
    action_id: str | None = "act-001",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "incident_id": incident_id,
        "occurred_at#audit_id": f"{occurred_at}#{audit_id}",
        "audit_id": audit_id,
        "action_id": action_id,
        "actor": actor,
        "operation": operation,
        "occurred_at": occurred_at,
        "outcome": outcome,
        "details": details if details is not None else {"routing_version": 2},
    }
    ddb_resource.Table("autorecover-audit-logs").put_item(Item=item)
    return item


def seed_action(
    ddb_resource: Any,
    *,
    action_id: str,
    incident_id: str,
    status: str = "SUCCEEDED",
    action_type: str = "INVENTORY_FAILOVER",
    target_service: str = "inventory-b",
    policy_id: str | None = "pol-inventory-failover",
    attempt_number: int = 1,
    requested_at: str = "2026-12-18T09:01:00Z",
    started_at: str | None = "2026-12-18T09:01:00Z",
    completed_at: str | None = "2026-12-18T09:01:02Z",
    message: str = "Failover succeeded",
    suppression_reason: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "action_id": action_id,
        "incident_id": incident_id,
        "policy_id": policy_id,
        "action_type": action_type,
        "target_service": target_service,
        "status": status,
        "attempt_number": attempt_number,
        "idempotency_key": f"{incident_id}:{action_type}:attempt-{attempt_number}",
        "requested_at": requested_at,
        "started_at": started_at,
        "completed_at": completed_at,
        "message": message,
        "suppression_reason": suppression_reason,
    }
    ddb_resource.Table("autorecover-recovery-actions").put_item(Item=item)
    return item


@pytest.fixture
def aws_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SECURITY_TOKEN", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")


@pytest.fixture
def ddb_resource(aws_credentials: None):
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        resource.create_table(
            TableName="autorecover-incidents",
            AttributeDefinitions=[
                {"AttributeName": "incident_id", "AttributeType": "S"},
                {"AttributeName": "status", "AttributeType": "S"},
                {"AttributeName": "updated_at", "AttributeType": "S"},
            ],
            KeySchema=[{"AttributeName": "incident_id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "gsi-status-updated",
                    "KeySchema": [
                        {"AttributeName": "status", "KeyType": "HASH"},
                        {"AttributeName": "updated_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        resource.create_table(
            TableName="autorecover-audit-logs",
            AttributeDefinitions=[
                {"AttributeName": "incident_id", "AttributeType": "S"},
                {"AttributeName": "occurred_at#audit_id", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "incident_id", "KeyType": "HASH"},
                {"AttributeName": "occurred_at#audit_id", "KeyType": "RANGE"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        resource.create_table(
            TableName="autorecover-recovery-actions",
            AttributeDefinitions=[
                {"AttributeName": "action_id", "AttributeType": "S"},
                {"AttributeName": "incident_id", "AttributeType": "S"},
                {"AttributeName": "requested_at", "AttributeType": "S"},
            ],
            KeySchema=[{"AttributeName": "action_id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "gsi-incident-id",
                    "KeySchema": [
                        {"AttributeName": "incident_id", "KeyType": "HASH"},
                        {"AttributeName": "requested_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        resource.create_table(
            TableName="autorecover-routing-config",
            AttributeDefinitions=[{"AttributeName": "config_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "config_id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        resource.create_table(
            TableName="autorecover-policies",
            AttributeDefinitions=[{"AttributeName": "policy_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "policy_id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        resource.create_table(
            TableName="autorecover-policy-guardrails",
            AttributeDefinitions=[
                {"AttributeName": "guardrail_key", "AttributeType": "S"}
            ],
            KeySchema=[{"AttributeName": "guardrail_key", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        resource.create_table(
            TableName="autorecover-evaluation-runs",
            AttributeDefinitions=[
                {"AttributeName": "run_id", "AttributeType": "S"},
                {"AttributeName": "mode", "AttributeType": "S"},
                {"AttributeName": "started_at", "AttributeType": "S"},
            ],
            KeySchema=[{"AttributeName": "run_id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "gsi-mode-started",
                    "KeySchema": [
                        {"AttributeName": "mode", "KeyType": "HASH"},
                        {"AttributeName": "started_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        yield resource


def seed_routing_config(
    ddb_resource: Any,
    *,
    active_inventory: str = "inventory-a",
    standby_inventory: str = "inventory-b",
    targets: dict[str, Any] | None = None,
    cooldown_until: str | None = None,
    version: int = 1,
) -> dict[str, Any]:
    item = {
        "config_id": "inventory-routing",
        "active_inventory": active_inventory,
        "standby_inventory": standby_inventory,
        "targets": targets
        if targets is not None
        else {
            "inventory-a": {
                "circuit_breaker_state": "CLOSED",
                "failure_count": 0,
                "opened_at": None,
                "cooldown_until": None,
            },
            "inventory-b": {
                "circuit_breaker_state": "CLOSED",
                "failure_count": 0,
                "opened_at": None,
                "cooldown_until": None,
            },
        },
        "cooldown_until": cooldown_until,
        "version": version,
        "updated_at": "2026-12-18T09:00:00Z",
        "updated_by": "bootstrap",
        "reason": "Seeded test routing config",
    }
    ddb_resource.Table("autorecover-routing-config").put_item(Item=item)
    return item


@pytest.fixture
def api_settings() -> Settings:
    return Settings(
        aws_region="us-east-1",
        dashboard_api_key=DASHBOARD_KEY,
        operator_api_key=OPERATOR_KEY,
    )


@pytest.fixture
def client(ddb_resource: Any, api_settings: Settings) -> TestClient:
    app = create_app(
        settings=api_settings,
        dynamodb_resource=ddb_resource,
        dynamodb_client=boto3.client("dynamodb", region_name="us-east-1"),
    )
    return TestClient(app)


@pytest.fixture
def dashboard_headers() -> dict[str, str]:
    return {"X-Dashboard-API-Key": DASHBOARD_KEY}


@pytest.fixture
def operator_headers() -> dict[str, str]:
    return {"X-Operator-API-Key": OPERATOR_KEY}
