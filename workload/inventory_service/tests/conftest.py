"""Shared pytest fixtures for Inventory Services A and B tests."""

from pathlib import Path
import sys
from types import SimpleNamespace
import boto3
from moto import mock_aws
import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.config import Settings
from app.handler import create_service, reset_cached_service


@pytest.fixture
def aws_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide dummy AWS credentials for moto."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SECURITY_TOKEN", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")


@pytest.fixture
def dynamodb_client(aws_credentials: None):
    """Create mocked DynamoDB tables matching infrastructure/template.yaml."""
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName="autorecover-inventory",
            AttributeDefinitions=[{"AttributeName": "sku", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "sku", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        client.create_table(
            TableName="autorecover-reservations",
            AttributeDefinitions=[
                {"AttributeName": "reservation_id", "AttributeType": "S"},
                {"AttributeName": "order_id", "AttributeType": "S"},
            ],
            KeySchema=[{"AttributeName": "reservation_id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "gsi-order-id",
                    "KeySchema": [{"AttributeName": "order_id", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )

        for sku, qty in [("SKU-123", 20), ("SKU-456", 10), ("SKU-EMPTY", 0)]:
            client.put_item(
                TableName="autorecover-inventory",
                Item={
                    "sku": {"S": sku},
                    "available_qty": {"N": str(qty)},
                    "reserved_qty": {"N": "0"},
                    "updated_at": {"S": "2026-12-18T09:00:00Z"},
                    "version": {"N": "1"},
                },
            )

        reset_cached_service()
        yield client
        reset_cached_service()


@pytest.fixture
def service_a(dynamodb_client):
    """Primary Inventory Service A instance."""
    return create_service(
        settings=Settings(
            service_id="inventory-a",
            service_role="primary",
            inventory_table="autorecover-inventory",
            reservations_table="autorecover-reservations",
        ),
        dynamodb_client=dynamodb_client,
    )


@pytest.fixture
def service_b(dynamodb_client):
    """Warm-standby Inventory Service B sharing the same DynamoDB tables."""
    return create_service(
        settings=Settings(
            service_id="inventory-b",
            service_role="standby",
            inventory_table="autorecover-inventory",
            reservations_table="autorecover-reservations",
        ),
        dynamodb_client=dynamodb_client,
    )


@pytest.fixture
def lambda_context():
    """Minimal Lambda context object."""
    return SimpleNamespace(aws_request_id="req-test-001")
