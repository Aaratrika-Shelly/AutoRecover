"""Shared pytest fixtures for Payment Service unit and integration tests."""

import json
from pathlib import Path
import sys
from threading import Lock
from types import SimpleNamespace
from typing import Any

import boto3
from moto import mock_aws
import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.config import Settings
from app.handler import create_service, reset_cached_service


class ThreadSafeDynamoDBProxy:
    """Serialize moto in-memory calls across threads to model DynamoDB atomicity."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._lock = Lock()

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._client, name)
        if not callable(attr):
            return attr

        def wrapped(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                return attr(*args, **kwargs)

        return wrapped


class FakeInventoryClient:
    """In-memory InventoryReservationClient double recording all calls."""

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []
        self.confirm_side_effect: Exception | None = None
        self.release_side_effect: Exception | None = None

    def confirm_reservation(
        self,
        *,
        reservation_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "operation": "confirm",
                "reservation_id": reservation_id,
                "idempotency_key": idempotency_key,
            }
        )
        if self.confirm_side_effect is not None:
            raise self.confirm_side_effect
        return {"reservation_id": reservation_id, "status": "CONFIRMED"}

    def release_reservation(
        self,
        *,
        reservation_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "operation": "release",
                "reservation_id": reservation_id,
                "idempotency_key": idempotency_key,
            }
        )
        if self.release_side_effect is not None:
            raise self.release_side_effect
        return {"reservation_id": reservation_id, "status": "RELEASED"}


def make_payment_payload(
    *,
    job_id: str = "payjob-001",
    order_id: str = "order-a1b2c3d4",
    customer_id: str = "customer-001",
    reservation_id: str | None = None,
    items: list[dict[str, Any]] | None = None,
    idempotency_key: str | None = None,
    enqueued_at: str = "2026-12-18T09:01:05Z",
) -> dict[str, Any]:
    """Build a valid Section 9.4 SQS payment job payload."""
    return {
        "job_id": job_id,
        "order_id": order_id,
        "customer_id": customer_id,
        "reservation_id": reservation_id or f"res-{order_id}",
        "items": items if items is not None else [{"sku": "SKU-123", "quantity": 2}],
        "idempotency_key": idempotency_key or f"{order_id}-payment",
        "enqueued_at": enqueued_at,
    }


def make_sqs_record(body: str | dict[str, Any], message_id: str = "msg-001") -> dict[str, Any]:
    """Build a minimal valid SQS event record dictionary."""
    return {
        "messageId": message_id,
        "receiptHandle": f"rh-{message_id}",
        "body": body if isinstance(body, str) else json.dumps(body),
        "attributes": {
            "ApproximateReceiveCount": "1",
            "SentTimestamp": "1734512465000",
            "SenderId": "123456789012",
            "ApproximateFirstReceiveTimestamp": "1734512465001",
        },
        "messageAttributes": {},
        "md5OfBody": "00000000000000000000000000000000",
        "eventSource": "aws:sqs",
        "eventSourceARN": "arn:aws:sqs:us-east-1:123456789012:autorecover-payment-queue",
        "awsRegion": "us-east-1",
    }


def seed_order(
    client: Any,
    *,
    order_id: str = "order-a1b2c3d4",
    customer_id: str = "customer-001",
    reservation_id: str | None = None,
    status: str = "PENDING_PAYMENT",
    items: list[dict[str, Any]] | None = None,
    payment_outcome: str | None = None,
    compensation_error: str | None = None,
    table_name: str = "autorecover-orders",
) -> None:
    """Insert an order record matching docs/schemas.md Section 9.3."""
    order_items = items if items is not None else [{"sku": "SKU-123", "quantity": 2}]
    item: dict[str, Any] = {
        "order_id": {"S": order_id},
        "customer_id": {"S": customer_id},
        "reservation_id": {"S": reservation_id or f"res-{order_id}"},
        "items": {
            "L": [
                {"M": {"sku": {"S": entry["sku"]}, "quantity": {"N": str(entry["quantity"])}}}
                for entry in order_items
            ]
        },
        "status": {"S": status},
        "idempotency_key": {"S": f"checkout-{order_id}"},
        "compensation_error": (
            {"S": compensation_error} if compensation_error is not None else {"NULL": True}
        ),
        "created_at": {"S": "2026-12-18T09:01:05Z"},
        "updated_at": {"S": "2026-12-18T09:01:05Z"},
    }
    if payment_outcome is not None:
        item["payment_outcome"] = {"S": payment_outcome}
    client.put_item(TableName=table_name, Item=item)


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
            TableName="autorecover-orders",
            AttributeDefinitions=[{"AttributeName": "order_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "order_id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        client.create_table(
            TableName="autorecover-payment-idempotency",
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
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
        reset_cached_service()
        yield client
        reset_cached_service()


@pytest.fixture
def fake_inventory() -> FakeInventoryClient:
    return FakeInventoryClient()


@pytest.fixture
def default_settings() -> Settings:
    return Settings(
        service_id="payment-service",
        orders_table="autorecover-orders",
        idempotency_table="autorecover-payment-idempotency",
        inventory_function_arn="arn:aws:lambda:us-east-1:123456789012:function:autorecover-inventory-a",
        simulated_outcome="success",
    )


@pytest.fixture
def payment_service(dynamodb_client, fake_inventory, default_settings):
    return create_service(
        settings=default_settings,
        dynamodb_client=dynamodb_client,
        inventory_client=fake_inventory,
    )


@pytest.fixture
def lambda_context():
    """Minimal Lambda context compatible with Powertools Idempotency."""
    return SimpleNamespace(
        aws_request_id="req-pay-001",
        function_name="autorecover-payment-service",
        memory_limit_in_mb=256,
        invoked_function_arn=(
            "arn:aws:lambda:us-east-1:123456789012:function:autorecover-payment-service"
        ),
        get_remaining_time_in_millis=lambda: 25000,
    )
