"""Shared pytest fixtures for dependency graph and blast-radius tests."""

from pathlib import Path
import sys

import boto3
from moto import mock_aws
import pytest

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))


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
    """Create mocked DynamoDB autorecover-routing-config table."""
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="ap-south-1")
        resource.create_table(
            TableName="autorecover-routing-config",
            AttributeDefinitions=[
                {"AttributeName": "config_id", "AttributeType": "S"}
            ],
            KeySchema=[{"AttributeName": "config_id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        yield resource


def seed_routing_config(
    dynamodb_resource,
    *,
    active_inventory: str = "inventory-a",
    standby_inventory: str = "inventory-b",
    version: int = 1,
) -> None:
    """Insert or update the inventory-routing item in mocked DynamoDB."""
    table = dynamodb_resource.Table("autorecover-routing-config")
    table.put_item(
        Item={
            "config_id": "inventory-routing",
            "active_inventory": active_inventory,
            "standby_inventory": standby_inventory,
            "targets": {
                "inventory-a": {
                    "circuit_breaker_state": "CLOSED"
                    if active_inventory == "inventory-a"
                    else "OPEN",
                    "failure_count": 0 if active_inventory == "inventory-a" else 5,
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
            "version": version,
            "updated_at": "2026-12-20T12:00:00Z",
            "updated_by": "test-suite",
        }
    )
