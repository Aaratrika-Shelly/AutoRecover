import io
import json

import pytest

from app.adapters.inventory_lambda import InventoryLambdaRouter
from app.models import CheckoutItem, InventoryReservationRequest
from app.services import InventoryError, InventoryUnavailableError


class FakeLambdaClient:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "Payload": io.BytesIO(json.dumps(self.result).encode("utf-8"))
        }


def test_reserve_inventory_invokes_router_with_expected_payload():
    client = FakeLambdaClient({
        "status_code": 200,
        "body": {
            "reservation_id": "reservation-123",
            "status": "RESERVED",
            "items": [{"sku": "SKU-1", "quantity": 2}],
        },
    })

    router = InventoryLambdaRouter(
        lambda_client=client,
        function_name="test-router",
    )

    request = InventoryReservationRequest(
        order_id="order-123",
        items=[CheckoutItem(sku="SKU-1", quantity=2)],
        idempotency_key="order-123-reservation",
    )

    result = router.reserve_inventory(request)

    payload = json.loads(client.calls[0]["Payload"])

    assert client.calls[0]["FunctionName"] == "test-router"
    assert payload["operation"] == "reserve"
    assert payload["order_id"] == "order-123"
    assert payload["idempotency_key"] == "order-123-reservation"
    assert result.reservation_id == "reservation-123"


def test_release_reservation_sends_order_and_idempotency_key():
    client = FakeLambdaClient({
        "status_code": 200,
        "body": {"status": "RELEASED"},
    })

    router = InventoryLambdaRouter(lambda_client=client)

    router.release_reservation("reservation-123", "order-123")

    payload = json.loads(client.calls[0]["Payload"])

    assert payload["operation"] == "release"
    assert payload["reservation_id"] == "reservation-123"
    assert payload["order_id"] == "order-123"
    assert payload["idempotency_key"] == "order-123-release"


def test_inventory_client_error_maps_to_inventory_error():
    client = FakeLambdaClient({
        "status_code": 409,
        "body": {
            "error": {"message": "Insufficient stock"}
        },
    })

    router = InventoryLambdaRouter(lambda_client=client)

    with pytest.raises(InventoryError, match="Insufficient stock"):
        router._invoke({"operation": "reserve"})


def test_inventory_server_error_maps_to_unavailable():
    client = FakeLambdaClient({
        "status_code": 503,
        "body": {
            "error": {"message": "Router unavailable"}
        },
    })

    router = InventoryLambdaRouter(lambda_client=client)

    with pytest.raises(InventoryUnavailableError, match="Router unavailable"):
        router._invoke({"operation": "reserve"})
