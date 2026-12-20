"""SQS batch processing, partial failures, and structured logging tests."""

import json
import logging
from unittest.mock import patch

from botocore.exceptions import ClientError

from app.config import Settings
from app.handler import create_service, lambda_handler
from app.repository import DynamoDBOrderRepository
from tests.conftest import make_payment_payload, make_sqs_record, seed_order


def test_batch_all_messages_succeed(
    payment_service, dynamodb_client, fake_inventory, lambda_context
) -> None:
    seed_order(dynamodb_client, order_id="order-b1")
    seed_order(dynamodb_client, order_id="order-b2")

    event = {
        "Records": [
            make_sqs_record(make_payment_payload(order_id="order-b1", job_id="j1"), "m1"),
            make_sqs_record(make_payment_payload(order_id="order-b2", job_id="j2"), "m2"),
        ]
    }
    response = lambda_handler(event, lambda_context, service=payment_service)

    assert response == {"batchItemFailures": []}
    assert len(fake_inventory.calls) == 2


def test_batch_partial_failure_isolates_invalid_and_missing_orders(
    payment_service, dynamodb_client, fake_inventory, lambda_context
) -> None:
    seed_order(dynamodb_client, order_id="order-good")

    event = {
        "Records": [
            make_sqs_record("{bad-json", "m-bad-json"),
            make_sqs_record(make_payment_payload(order_id="order-good"), "m-good"),
            make_sqs_record(make_payment_payload(order_id="order-missing"), "m-missing"),
        ]
    }
    response = lambda_handler(event, lambda_context, service=payment_service)

    failed_ids = {item["itemIdentifier"] for item in response["batchItemFailures"]}
    assert failed_ids == {"m-bad-json", "m-missing"}

    repo = DynamoDBOrderRepository(
        orders_table="autorecover-orders", dynamodb_client=dynamodb_client
    )
    assert repo.get_order("order-good")["status"] == "PAID"
    assert len(fake_inventory.calls) == 1


def test_batch_all_failures_return_batch_item_failures_without_crashing(
    payment_service, lambda_context
) -> None:
    event = {
        "Records": [
            make_sqs_record("{invalid", "m1"),
            make_sqs_record(make_payment_payload(items=[]), "m2"),
        ]
    }
    response = lambda_handler(event, lambda_context, service=payment_service)

    failed_ids = {item["itemIdentifier"] for item in response["batchItemFailures"]}
    assert failed_ids == {"m1", "m2"}


def test_transient_dynamodb_error_returns_record_for_retry(
    dynamodb_client, fake_inventory, lambda_context
) -> None:
    seed_order(dynamodb_client, order_id="order-transient")
    svc = create_service(
        settings=Settings(simulated_outcome="success"),
        dynamodb_client=dynamodb_client,
        inventory_client=fake_inventory,
    )
    event = {
        "Records": [
            make_sqs_record(make_payment_payload(order_id="order-transient"), "m-retry")
        ]
    }

    with patch.object(
        svc._order_repository,
        "transition_from_pending",
        side_effect=ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "busy"}},
            "UpdateItem",
        ),
    ):
        response = lambda_handler(event, lambda_context, service=svc)

    assert response == {"batchItemFailures": [{"itemIdentifier": "m-retry"}]}
    assert fake_inventory.calls == []


def test_structured_logging_includes_correlation_fields_and_no_raw_body(
    payment_service, dynamodb_client, lambda_context
) -> None:
    seed_order(dynamodb_client, order_id="order-log")
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger("autorecover.payment_service")
    capture = _Capture()
    logger.addHandler(capture)
    try:
        event = {
            "Records": [
                make_sqs_record(
                    make_payment_payload(
                        order_id="order-log",
                        job_id="payjob-log",
                        customer_id="customer-secret-id",
                    ),
                    "msg-log-1",
                )
            ]
        }
        response = lambda_handler(event, lambda_context, service=payment_service)
    finally:
        logger.removeHandler(capture)

    assert response == {"batchItemFailures": []}
    assert len(records) == 1
    fields = records[0].structured_fields
    assert fields["service_id"] == "payment-service"
    assert fields["request_id"] == "req-pay-001"
    assert fields["message_id"] == "msg-log-1"
    assert fields["job_id"] == "payjob-log"
    assert fields["order_id"] == "order-log"
    assert fields["reservation_id"] == "res-order-log"
    assert fields["order_status"] == "PAID"
    assert fields["reservation_status"] == "CONFIRMED"
    assert fields["processing_status"] == "PROCESSED"
    assert "duration_ms" in fields
    formatted = json.dumps(fields)
    assert "customer-secret-id" not in formatted
