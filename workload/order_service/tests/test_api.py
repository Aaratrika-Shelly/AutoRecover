import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import (
    IdempotencyConflictError,
    InventoryError,
    InventoryUnavailableError,
    OrderPersistenceError,
    CompensationError,
)

client = TestClient(app)

VALID_REQUEST = {
    "customer_id": "api-test-001",
    "items": [{"sku": "SKU-123", "quantity": 2}],
    "idempotency_key": "api-test-key-001",
}


class FailingService:
    def __init__(self, error):
        self.error = error

    def checkout(self, request):
        raise self.error


@pytest.mark.parametrize(
    "error, expected_status, expected_code",
    [
        (
            IdempotencyConflictError("Duplicate key"),
            409,
            "IDEMPOTENCY_CONFLICT",
        ),
        (
            InventoryError("Insufficient stock"),
            409,
            "INSUFFICIENT_INVENTORY",
        ),
        (
            InventoryUnavailableError("Router unavailable"),
            503,
            "SERVICE_UNAVAILABLE",
        ),
        (
            CompensationError("Rollback failed"),
            500,
            "INTERNAL_SERVER_ERROR",
        ),
        (
            OrderPersistenceError("Database failed"),
            503,
            "SERVICE_UNAVAILABLE",
        ),
    ],
)
def test_checkout_exception_http_mapping(
    monkeypatch,
    error,
    expected_status,
    expected_code,
):
    monkeypatch.setattr(
        "app.main.get_order_service",
        lambda: FailingService(error),
    )

    response = client.post(
        "/api/v1/checkout",
        json=VALID_REQUEST,
        headers={"x-request-id": "test-request-001"},
    )

    assert response.status_code == expected_status

    body = response.json()

    assert "error" in body
    assert body["error"]["code"] == expected_code
    assert body["error"]["message"]
    assert body["error"]["request_id"] == "test-request-001"
    assert response.headers["x-request-id"] == "test-request-001"


def test_health_endpoint():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_invalid_checkout_request_uses_error_envelope():
    response = client.post(
        "/api/v1/checkout",
        json={"customer_id": ""},
    )

    assert response.status_code == 422

    body = response.json()

    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["message"]
    assert body["error"]["request_id"]
