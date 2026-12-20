"""Validation tests for the SQS payment message contract (docs/schemas.md 9.4)."""

import json
import pytest

from app.exceptions import PaymentValidationError
from app.service import parse_payment_job
from tests.conftest import make_payment_payload


def test_valid_payment_message_parses_cleanly() -> None:
    payload = make_payment_payload()
    parsed = parse_payment_job(json.dumps(payload))

    assert parsed.job_id == "payjob-001"
    assert parsed.order_id == "order-a1b2c3d4"
    assert parsed.customer_id == "customer-001"
    assert parsed.reservation_id == "res-order-a1b2c3d4"
    assert parsed.items[0].sku == "SKU-123"
    assert parsed.items[0].quantity == 2
    assert parsed.idempotency_key == "order-a1b2c3d4-payment"
    assert parsed.enqueued_at == "2026-12-18T09:01:05Z"


def test_unknown_additive_fields_are_ignored() -> None:
    payload = make_payment_payload()
    payload["future_metadata"] = {"trace_id": "abc"}
    parsed = parse_payment_job(payload)
    assert parsed.order_id == "order-a1b2c3d4"


def test_invalid_json_raises_validation_error() -> None:
    with pytest.raises(PaymentValidationError, match="valid JSON"):
        parse_payment_job("{not-valid-json")


def test_non_object_json_raises_validation_error() -> None:
    with pytest.raises(PaymentValidationError, match="JSON object"):
        parse_payment_job(json.dumps(["unexpected", "list"]))


@pytest.mark.parametrize(
    "missing_field",
    [
        "job_id",
        "order_id",
        "customer_id",
        "reservation_id",
        "items",
        "idempotency_key",
        "enqueued_at",
    ],
)
def test_missing_required_field_rejected(missing_field: str) -> None:
    payload = make_payment_payload()
    del payload[missing_field]
    with pytest.raises(PaymentValidationError):
        parse_payment_job(payload)


@pytest.mark.parametrize(
    "field",
    ["job_id", "order_id", "customer_id", "reservation_id", "idempotency_key"],
)
def test_empty_or_whitespace_identifiers_rejected(field: str) -> None:
    payload = make_payment_payload()
    payload[field] = "   "
    with pytest.raises(PaymentValidationError):
        parse_payment_job(payload)


@pytest.mark.parametrize("bad_quantity", [0, -3, 2.5, "2", True, None])
def test_invalid_item_quantity_rejected(bad_quantity) -> None:
    payload = make_payment_payload(items=[{"sku": "SKU-123", "quantity": bad_quantity}])
    with pytest.raises(PaymentValidationError):
        parse_payment_job(payload)


def test_empty_items_or_blank_sku_rejected() -> None:
    with pytest.raises(PaymentValidationError):
        parse_payment_job(make_payment_payload(items=[]))
    with pytest.raises(PaymentValidationError):
        parse_payment_job(make_payment_payload(items=[{"sku": "  ", "quantity": 1}]))


@pytest.mark.parametrize(
    "bad_timestamp",
    [
        "not-a-timestamp",
        "2026-12-18T09:01:05",
        "2026-12-18T09:01:05+05:30",
        "2026-13-45T99:00:00Z",
        "",
    ],
)
def test_invalid_timestamp_rejected(bad_timestamp: str) -> None:
    payload = make_payment_payload(enqueued_at=bad_timestamp)
    with pytest.raises(PaymentValidationError):
        parse_payment_job(payload)


def test_utc_plus_zero_offset_timestamp_accepted() -> None:
    payload = make_payment_payload(enqueued_at="2026-12-18T09:01:05+00:00")
    parsed = parse_payment_job(payload)
    assert parsed.enqueued_at == "2026-12-18T09:01:05+00:00"
