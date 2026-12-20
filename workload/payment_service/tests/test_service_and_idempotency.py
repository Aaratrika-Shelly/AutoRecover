"""Service, Powertools idempotency, compensation, and end-to-end integration tests."""

import importlib.util
import io
import json
from pathlib import Path
from unittest.mock import patch

from aws_lambda_powertools.utilities.idempotency.exceptions import (
    IdempotencyAlreadyInProgressError,
    IdempotencyPersistenceLayerError,
    IdempotencyValidationError,
)
from botocore.exceptions import ClientError
import pytest

from app.config import Settings
from app.exceptions import OrderStateConflictError, ReservationIntegrationError
from app.handler import create_service
from app.inventory_client import LambdaInventoryClient
from app.models import PaymentJobMessage
from app.repository import DynamoDBOrderRepository
from app.service import build_idempotency_persistence
from tests.conftest import make_payment_payload, seed_order


def _job(**kwargs) -> PaymentJobMessage:
    return PaymentJobMessage.model_validate(make_payment_payload(**kwargs))


def test_success_transitions_order_to_paid_and_confirms_reservation(
    payment_service, dynamodb_client, fake_inventory, lambda_context
) -> None:
    seed_order(dynamodb_client, order_id="order-ok", status="PENDING_PAYMENT")

    result = payment_service.process_payment_job(_job(order_id="order-ok"), lambda_context)

    assert result.order_status == "PAID"
    assert result.payment_outcome == "PAID"
    assert result.reservation_status == "CONFIRMED"
    assert result.processing_status == "PROCESSED"
    assert fake_inventory.calls == [
        {
            "operation": "confirm",
            "reservation_id": "res-order-ok",
            "idempotency_key": "order-ok-confirm",
        }
    ]
    repo = DynamoDBOrderRepository(
        orders_table="autorecover-orders", dynamodb_client=dynamodb_client
    )
    assert repo.get_order("order-ok")["status"] == "PAID"


def test_failure_transitions_order_to_payment_failed_and_releases_reservation(
    dynamodb_client, fake_inventory, lambda_context
) -> None:
    service = create_service(
        settings=Settings(simulated_outcome="failure"),
        dynamodb_client=dynamodb_client,
        inventory_client=fake_inventory,
    )
    seed_order(dynamodb_client, order_id="order-fail", status="PENDING_PAYMENT")

    result = service.process_payment_job(_job(order_id="order-fail"), lambda_context)

    assert result.order_status == "PAYMENT_FAILED"
    assert result.payment_outcome == "PAYMENT_FAILED"
    assert result.reservation_status == "RELEASED"
    assert result.processing_status == "PROCESSED"
    assert fake_inventory.calls == [
        {
            "operation": "release",
            "reservation_id": "res-order-fail",
            "idempotency_key": "order-fail-release",
        }
    ]


def test_confirm_failure_marks_compensation_pending_and_retry_completes_safely(
    payment_service, dynamodb_client, fake_inventory, lambda_context
) -> None:
    seed_order(dynamodb_client, order_id="order-comp-ok", status="PENDING_PAYMENT")
    fake_inventory.confirm_side_effect = ReservationIntegrationError(
        operation="confirm",
        reservation_id="res-order-comp-ok",
        message="Inventory service temporarily unavailable",
        retryable=True,
        status_code=503,
    )

    with pytest.raises(ReservationIntegrationError):
        payment_service.process_payment_job(_job(order_id="order-comp-ok"), lambda_context)

    repo = DynamoDBOrderRepository(
        orders_table="autorecover-orders", dynamodb_client=dynamodb_client
    )
    mid = repo.get_order("order-comp-ok")
    assert mid["status"] == "COMPENSATION_PENDING"
    assert mid["payment_outcome"] == "PAID"
    assert "temporarily unavailable" in mid["compensation_error"]

    # Retry once Inventory recovers — preserves PAID and confirms reservation
    fake_inventory.confirm_side_effect = None
    retried = payment_service.process_payment_job(
        _job(order_id="order-comp-ok", job_id="payjob-retry"),
        lambda_context,
    )
    assert retried.order_status == "PAID"
    assert retried.reservation_status == "CONFIRMED"
    assert retried.processing_status == "PROCESSED"

    final = repo.get_order("order-comp-ok")
    assert final["status"] == "PAID"
    assert final["payment_outcome"] == "PAID"
    assert final["compensation_error"] is None
    assert [c["operation"] for c in fake_inventory.calls] == ["confirm", "confirm"]


def test_release_failure_marks_compensation_pending_and_retry_releases(
    dynamodb_client, fake_inventory, lambda_context
) -> None:
    service = create_service(
        settings=Settings(simulated_outcome="failure"),
        dynamodb_client=dynamodb_client,
        inventory_client=fake_inventory,
    )
    seed_order(dynamodb_client, order_id="order-comp-fail", status="PENDING_PAYMENT")
    fake_inventory.release_side_effect = ReservationIntegrationError(
        operation="release",
        reservation_id="res-order-comp-fail",
        message="Inventory release throttled",
        retryable=True,
        status_code=429,
    )

    with pytest.raises(ReservationIntegrationError):
        service.process_payment_job(_job(order_id="order-comp-fail"), lambda_context)

    repo = DynamoDBOrderRepository(
        orders_table="autorecover-orders", dynamodb_client=dynamodb_client
    )
    assert repo.get_order("order-comp-fail")["status"] == "COMPENSATION_PENDING"
    assert repo.get_order("order-comp-fail")["payment_outcome"] == "PAYMENT_FAILED"

    fake_inventory.release_side_effect = None
    retried = service.process_payment_job(
        _job(order_id="order-comp-fail"), lambda_context
    )
    assert retried.order_status == "PAYMENT_FAILED"
    assert retried.reservation_status == "RELEASED"
    assert repo.get_order("order-comp-fail")["status"] == "PAYMENT_FAILED"
    assert repo.get_order("order-comp-fail")["compensation_error"] is None


def test_order_service_compensation_pending_without_payment_outcome_rejected(
    payment_service, dynamodb_client, fake_inventory, lambda_context
) -> None:
    seed_order(
        dynamodb_client,
        order_id="order-checkout-comp",
        status="COMPENSATION_PENDING",
        payment_outcome=None,
        compensation_error="Order Service release failed",
    )

    with pytest.raises(OrderStateConflictError):
        payment_service.process_payment_job(
            _job(order_id="order-checkout-comp"), lambda_context
        )
    assert fake_inventory.calls == []


@pytest.mark.parametrize(
    ("existing_status", "expected_processing_status"),
    [
        ("PAID", "ALREADY_PROCESSED"),
        ("PAYMENT_FAILED", "ALREADY_PROCESSED"),
        ("CANCELLED", "IGNORED_CANCELLED"),
    ],
)
def test_already_finalized_or_cancelled_order_skips_inventory_calls(
    payment_service,
    dynamodb_client,
    fake_inventory,
    lambda_context,
    existing_status: str,
    expected_processing_status: str,
) -> None:
    seed_order(dynamodb_client, order_id="order-done", status=existing_status)

    result = payment_service.process_payment_job(
        _job(order_id="order-done"), lambda_context
    )
    assert result.order_status == existing_status
    assert result.processing_status == expected_processing_status
    assert fake_inventory.calls == []


def test_powertools_idempotency_reuses_completed_result_without_side_effects(
    payment_service, dynamodb_client, fake_inventory, lambda_context
) -> None:
    seed_order(dynamodb_client, order_id="order-idem", status="PENDING_PAYMENT")

    first = payment_service.process_payment_job(
        _job(order_id="order-idem", job_id="payjob-1"), lambda_context
    )
    # Second delivery with a different job_id/enqueued_at for the same business order
    second = payment_service.process_payment_job(
        _job(
            order_id="order-idem",
            job_id="payjob-2",
            enqueued_at="2026-12-18T09:05:00Z",
        ),
        lambda_context,
    )

    assert second == first
    assert len(fake_inventory.calls) == 1

    # Conflicting business payload for the same order_id is rejected
    with pytest.raises(IdempotencyValidationError):
        payment_service.process_payment_job(
            _job(
                order_id="order-idem",
                items=[{"sku": "SKU-OTHER", "quantity": 99}],
            ),
            lambda_context,
        )


def test_in_progress_duplicate_raises_already_in_progress(
    dynamodb_client, lambda_context
) -> None:
    seed_order(dynamodb_client, order_id="order-inprog", status="PENDING_PAYMENT")
    job = _job(order_id="order-inprog")
    observed_error: list[Exception] = []

    class _ReentrantInventoryClient:
        def __init__(self) -> None:
            self.calls = 0
            self.service = None

        def confirm_reservation(self, *, reservation_id: str, idempotency_key: str) -> dict:
            self.calls += 1
            if self.calls == 1 and self.service is not None:
                try:
                    # Simulate a duplicate SQS delivery arriving while the first is in progress.
                    self.service.process_payment_job(job, lambda_context)
                except Exception as exc:  # pragma: no branch - asserted below
                    observed_error.append(exc)
            return {"reservation_id": reservation_id, "status": "CONFIRMED"}

        def release_reservation(self, *, reservation_id: str, idempotency_key: str) -> dict:
            return {"reservation_id": reservation_id, "status": "RELEASED"}

    reentrant_inv = _ReentrantInventoryClient()
    svc = create_service(
        settings=Settings(simulated_outcome="success"),
        dynamodb_client=dynamodb_client,
        inventory_client=reentrant_inv,
    )
    reentrant_inv.service = svc

    result = svc.process_payment_job(job, lambda_context)
    assert result.order_status == "PAID"
    assert result.reservation_status == "CONFIRMED"
    assert reentrant_inv.calls == 1
    assert len(observed_error) == 1
    assert isinstance(observed_error[0], IdempotencyAlreadyInProgressError)


def test_idempotency_persistence_failure_propagates(
    dynamodb_client, fake_inventory, lambda_context
) -> None:
    seed_order(dynamodb_client, order_id="order-idem-err", status="PENDING_PAYMENT")
    persistence = build_idempotency_persistence(
        table_name="autorecover-payment-idempotency",
        dynamodb_client=dynamodb_client,
    )
    with patch.object(
        persistence,
        "save_inprogress",
        side_effect=IdempotencyPersistenceLayerError(
            "DynamoDB unavailable",
            ClientError(
                {"Error": {"Code": "InternalServerError", "Message": "boom"}},
                "PutItem",
            ),
        ),
    ):
        svc = create_service(
            settings=Settings(simulated_outcome="success"),
            dynamodb_client=dynamodb_client,
            inventory_client=fake_inventory,
            persistence_store=persistence,
        )
        with pytest.raises(IdempotencyPersistenceLayerError):
            svc.process_payment_job(_job(order_id="order-idem-err"), lambda_context)
    assert fake_inventory.calls == []


def test_end_to_end_with_real_inventory_service_confirm_and_release(
    dynamodb_client, lambda_context
) -> None:
    """Verify Payment Service integrates cleanly with the real Inventory Service contract."""
    inv_handler_path = (
        Path(__file__).resolve().parents[2]
        / "inventory_service"
        / "app"
        / "handler.py"
    )
    spec = importlib.util.spec_from_file_location("inventory_app_check", inv_handler_path)
    assert spec is not None and spec.loader is not None

    # Load inventory_service modules in an isolated import context without clobbering `app`.
    import sys

    inv_root = str(Path(__file__).resolve().parents[2] / "inventory_service")
    saved_modules = {k: v for k, v in sys.modules.items() if k == "app" or k.startswith("app.")}
    for key in list(saved_modules):
        del sys.modules[key]
    sys.path.insert(0, inv_root)
    try:
        import app.handler as inv_handler

        inv_service = inv_handler.create_service(dynamodb_client=dynamodb_client)
        dynamodb_client.put_item(
            TableName="autorecover-inventory",
            Item={
                "sku": {"S": "SKU-123"},
                "available_qty": {"N": "10"},
                "reserved_qty": {"N": "0"},
                "updated_at": {"S": "2026-12-18T09:00:00Z"},
                "version": {"N": "1"},
            },
        )
        assert inv_handler.lambda_handler(
            {
                "operation": "reserve",
                "order_id": "order-e2e-ok",
                "items": [{"sku": "SKU-123", "quantity": 3}],
                "idempotency_key": "order-e2e-ok-reservation",
            },
            lambda_context,
            service=inv_service,
        )["status_code"] == 200
        assert inv_handler.lambda_handler(
            {
                "operation": "reserve",
                "order_id": "order-e2e-fail",
                "items": [{"sku": "SKU-123", "quantity": 2}],
                "idempotency_key": "order-e2e-fail-reservation",
            },
            lambda_context,
            service=inv_service,
        )["status_code"] == 200

        def invoke_real_inventory(**kwargs):
            payload = json.loads(kwargs["Payload"].decode("utf-8"))
            response = inv_handler.lambda_handler(
                payload, lambda_context, service=inv_service
            )
            return {"Payload": io.BytesIO(json.dumps(response).encode("utf-8"))}

    finally:
        sys.path.remove(inv_root)
        for key in list(sys.modules):
            if key == "app" or key.startswith("app."):
                del sys.modules[key]
        sys.modules.update(saved_modules)

    class _AdapterLambdaClient:
        def invoke(self, **kwargs):
            return invoke_real_inventory(**kwargs)

    seed_order(
        dynamodb_client,
        order_id="order-e2e-ok",
        items=[{"sku": "SKU-123", "quantity": 3}],
    )
    seed_order(
        dynamodb_client,
        order_id="order-e2e-fail",
        items=[{"sku": "SKU-123", "quantity": 2}],
    )

    inv_client = LambdaInventoryClient(
        function_arn="arn:aws:lambda:us-east-1:123456789012:function:autorecover-inventory-a",
        lambda_client=_AdapterLambdaClient(),
    )
    svc_ok = create_service(
        settings=Settings(simulated_outcome="success"),
        dynamodb_client=dynamodb_client,
        inventory_client=inv_client,
    )
    svc_fail = create_service(
        settings=Settings(simulated_outcome="failure"),
        dynamodb_client=dynamodb_client,
        inventory_client=inv_client,
    )

    ok_res = svc_ok.process_payment_job(
        _job(order_id="order-e2e-ok", items=[{"sku": "SKU-123", "quantity": 3}]),
        lambda_context,
    )
    fail_res = svc_fail.process_payment_job(
        _job(order_id="order-e2e-fail", items=[{"sku": "SKU-123", "quantity": 2}]),
        lambda_context,
    )

    assert ok_res.order_status == "PAID"
    assert ok_res.reservation_status == "CONFIRMED"
    assert fail_res.order_status == "PAYMENT_FAILED"
    assert fail_res.reservation_status == "RELEASED"

    # Stock started at 10; 3 confirmed (sold), 2 released (restored) -> 7 available, 0 reserved
    stock = dynamodb_client.get_item(
        TableName="autorecover-inventory", Key={"sku": {"S": "SKU-123"}}, ConsistentRead=True
    )["Item"]
    assert int(stock["available_qty"]["N"]) == 7
    assert int(stock["reserved_qty"]["N"]) == 0
