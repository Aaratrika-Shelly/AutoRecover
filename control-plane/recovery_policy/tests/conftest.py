"""Shared pytest fixtures for Recovery Policy Engine tests."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import boto3
from moto import mock_aws
import pytest

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))


class FakeClock:
    """Deterministic UTC clock for testing cooldown windows."""

    def __init__(self, initial: datetime | None = None) -> None:
        self.current = initial or datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: int) -> datetime:
        self.current = self.current + timedelta(seconds=seconds)
        return self.current


@pytest.fixture
def fake_clock() -> FakeClock:
    """Provide a deterministic controllable UTC clock."""
    return FakeClock()


@pytest.fixture
def aws_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide dummy AWS credentials for moto."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SECURITY_TOKEN", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")


@pytest.fixture
def dynamodb_resource(aws_credentials: None):
    """Create mocked DynamoDB control-plane tables for policy evaluation."""
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="ap-south-1")
        resource.create_table(
            TableName="autorecover-policies",
            AttributeDefinitions=[{"AttributeName": "policy_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "policy_id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        resource.create_table(
            TableName="autorecover-incidents",
            AttributeDefinitions=[{"AttributeName": "incident_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "incident_id", "KeyType": "HASH"}],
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
            TableName="autorecover-policy-guardrails",
            AttributeDefinitions=[
                {"AttributeName": "guardrail_key", "AttributeType": "S"}
            ],
            KeySchema=[{"AttributeName": "guardrail_key", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        resource.create_table(
            TableName="autorecover-routing-config",
            AttributeDefinitions=[{"AttributeName": "config_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "config_id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        yield resource


def seed_routing_config(
    dynamodb_resource,
    *,
    active_inventory: str = "inventory-a",
    standby_inventory: str = "inventory-b",
    standby_cb_state: str = "CLOSED",
    cooldown_until: str | None = None,
    version: int = 1,
) -> None:
    """Seed autorecover-routing-config in mocked DynamoDB."""
    table = dynamodb_resource.Table("autorecover-routing-config")
    item = {
        "config_id": "inventory-routing",
        "active_inventory": active_inventory,
        "standby_inventory": standby_inventory,
        "targets": {
            active_inventory: {
                "circuit_breaker_state": "CLOSED",
                "failure_count": 0,
            },
            standby_inventory: {
                "circuit_breaker_state": standby_cb_state,
                "failure_count": 0,
            },
        },
        "version": version,
    }
    if cooldown_until is not None:
        item["cooldown_until"] = cooldown_until
    table.put_item(Item=item)
