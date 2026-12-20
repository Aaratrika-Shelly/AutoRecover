"""Unit tests for LambdaInventoryClient."""

import io
import json

from botocore.exceptions import ClientError
import pytest

from app.exceptions import ReservationIntegrationError
from app.inventory_client import LambdaInventoryClient


class _FakeLambdaClient:
    def __init__(self, response=None, error=None) -> None:
        self.response = response
        self.error = error
        self.invocations: list[dict] = []

    def invoke(self, **kwargs):
        self.invocations.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


def _payload_stream(body: dict) -> dict:
    return {"Payload": io.BytesIO(json.dumps(body).encode("utf-8"))}


def test_confirm_reservation_success() -> None:
    fake = _FakeLambdaClient(
        response=_payload_stream(
            {
                "status_code": 200,
                "body": {"reservation_id": "res-1", "status": "CONFIRMED"},
            }
        )
    )
    client = LambdaInventoryClient(function_arn="arn:inv", lambda_client=fake)

    result = client.confirm_reservation(
        reservation_id="res-1", idempotency_key="order-1-confirm"
    )
    assert result == {"reservation_id": "res-1", "status": "CONFIRMED"}
    sent_payload = json.loads(fake.invocations[0]["Payload"].decode("utf-8"))
    assert sent_payload == {
        "operation": "confirm",
        "reservation_id": "res-1",
        "idempotency_key": "order-1-confirm",
    }


def test_release_reservation_success() -> None:
    fake = _FakeLambdaClient(
        response=_payload_stream(
            {
                "status_code": 200,
                "body": {"reservation_id": "res-1", "status": "RELEASED"},
            }
        )
    )
    client = LambdaInventoryClient(function_arn="arn:inv", lambda_client=fake)

    result = client.release_reservation(
        reservation_id="res-1", idempotency_key="order-1-release"
    )
    assert result == {"reservation_id": "res-1", "status": "RELEASED"}


def test_upstream_503_is_retryable() -> None:
    fake = _FakeLambdaClient(
        response=_payload_stream(
            {
                "status_code": 503,
                "body": {
                    "error": {
                        "code": "SERVICE_UNAVAILABLE",
                        "message": "Circuit breaker OPEN",
                    }
                },
            }
        )
    )
    client = LambdaInventoryClient(function_arn="arn:inv", lambda_client=fake)

    with pytest.raises(ReservationIntegrationError) as exc_info:
        client.confirm_reservation(reservation_id="res-1", idempotency_key="k1")
    assert exc_info.value.retryable is True
    assert exc_info.value.details["status_code"] == 503
    assert exc_info.value.details["upstream_code"] == "SERVICE_UNAVAILABLE"


def test_upstream_409_is_non_retryable() -> None:
    fake = _FakeLambdaClient(
        response=_payload_stream(
            {
                "status_code": 409,
                "body": {
                    "error": {
                        "code": "STATE_CONFLICT",
                        "message": "Reservation already RELEASED",
                    }
                },
            }
        )
    )
    client = LambdaInventoryClient(function_arn="arn:inv", lambda_client=fake)

    with pytest.raises(ReservationIntegrationError) as exc_info:
        client.confirm_reservation(reservation_id="res-1", idempotency_key="k1")
    assert exc_info.value.retryable is False
    assert exc_info.value.details["status_code"] == 409


def test_function_error_and_client_error_raise_retryable_integration_error() -> None:
    fake_fn_err = _FakeLambdaClient(
        response={"FunctionError": "Unhandled", "Payload": io.BytesIO(b"{}")}
    )
    client1 = LambdaInventoryClient(function_arn="arn:inv", lambda_client=fake_fn_err)
    with pytest.raises(ReservationIntegrationError) as exc1:
        client1.release_reservation(reservation_id="res-1", idempotency_key="k1")
    assert exc1.value.retryable is True

    fake_boto_err = _FakeLambdaClient(
        error=ClientError(
            {"Error": {"Code": "TooManyRequestsException", "Message": "Throttled"}},
            "Invoke",
        )
    )
    client2 = LambdaInventoryClient(function_arn="arn:inv", lambda_client=fake_boto_err)
    with pytest.raises(ReservationIntegrationError) as exc2:
        client2.confirm_reservation(reservation_id="res-1", idempotency_key="k1")
    assert exc2.value.retryable is True
    assert exc2.value.details["upstream_code"] == "TooManyRequestsException"


def test_malformed_response_raises_retryable_error() -> None:
    fake = _FakeLambdaClient(response={"Payload": io.BytesIO(b"not-json")})
    client = LambdaInventoryClient(function_arn="arn:inv", lambda_client=fake)
    with pytest.raises(ReservationIntegrationError) as exc_info:
        client.confirm_reservation(reservation_id="res-1", idempotency_key="k1")
    assert exc_info.value.retryable is True
