"""Lambda invocation client for Inventory Service confirm and release operations."""

import json
from typing import Any, Protocol

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.exceptions import ReservationIntegrationError
from app.models import ReservationAction, ReservationStatus


class InventoryReservationClient(Protocol):
    """Interface for confirming or releasing inventory reservations."""

    def confirm_reservation(
        self,
        *,
        reservation_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Confirm a RESERVED reservation after successful payment."""
        ...

    def release_reservation(
        self,
        *,
        reservation_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Release a RESERVED reservation after failed payment."""
        ...


class LambdaInventoryClient:
    """Invoke the existing Inventory Service Lambda using direct boto3 invoke."""

    def __init__(
        self,
        *,
        function_arn: str,
        lambda_client: Any | None = None,
    ) -> None:
        self._function_arn = function_arn
        self._client = lambda_client or boto3.client("lambda")

    def confirm_reservation(
        self,
        *,
        reservation_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return self._invoke_operation(
            operation="confirm",
            expected_status="CONFIRMED",
            reservation_id=reservation_id,
            idempotency_key=idempotency_key,
        )

    def release_reservation(
        self,
        *,
        reservation_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return self._invoke_operation(
            operation="release",
            expected_status="RELEASED",
            reservation_id=reservation_id,
            idempotency_key=idempotency_key,
        )

    def _invoke_operation(
        self,
        *,
        operation: ReservationAction,
        expected_status: ReservationStatus,
        reservation_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        payload = {
            "operation": operation,
            "reservation_id": reservation_id,
            "idempotency_key": idempotency_key,
        }
        try:
            response = self._client.invoke(
                FunctionName=self._function_arn,
                InvocationType="RequestResponse",
                Payload=json.dumps(payload).encode("utf-8"),
            )
        except (ClientError, BotoCoreError) as exc:
            error_code = (
                exc.response.get("Error", {}).get("Code")
                if isinstance(exc, ClientError)
                else type(exc).__name__
            )
            raise ReservationIntegrationError(
                operation=operation,
                reservation_id=reservation_id,
                message=f"Inventory Service {operation} invocation failed",
                retryable=True,
                upstream_code=error_code,
            ) from exc

        if response.get("FunctionError"):
            raise ReservationIntegrationError(
                operation=operation,
                reservation_id=reservation_id,
                message=f"Inventory Service Lambda reported execution error during {operation}",
                retryable=True,
                upstream_code=str(response["FunctionError"]),
            )

        raw_payload = response.get("Payload")
        try:
            raw_bytes = raw_payload.read() if hasattr(raw_payload, "read") else raw_payload
            parsed = json.loads(raw_bytes)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ReservationIntegrationError(
                operation=operation,
                reservation_id=reservation_id,
                message=f"Inventory Service returned malformed response for {operation}",
                retryable=True,
            ) from exc

        if not isinstance(parsed, dict):
            raise ReservationIntegrationError(
                operation=operation,
                reservation_id=reservation_id,
                message=f"Inventory Service returned non-object response for {operation}",
                retryable=True,
            )

        status_code = parsed.get("status_code")
        body = parsed.get("body")
        if status_code == 200 and isinstance(body, dict):
            actual_status = body.get("status")
            actual_reservation_id = body.get("reservation_id")
            if (
                actual_status == expected_status
                and actual_reservation_id == reservation_id
            ):
                return body
            raise ReservationIntegrationError(
                operation=operation,
                reservation_id=reservation_id,
                message=f"Inventory Service returned unexpected status for {operation}",
                retryable=True,
                status_code=200,
            )

        error_obj = body.get("error", {}) if isinstance(body, dict) else {}
        upstream_code = (
            error_obj.get("code") if isinstance(error_obj, dict) else None
        )
        upstream_message = (
            error_obj.get("message")
            if isinstance(error_obj, dict) and isinstance(error_obj.get("message"), str)
            else f"Inventory Service {operation} returned status {status_code}"
        )
        retryable = status_code is None or status_code >= 500 or status_code == 429
        raise ReservationIntegrationError(
            operation=operation,
            reservation_id=reservation_id,
            message=upstream_message,
            retryable=retryable,
            status_code=status_code if isinstance(status_code, int) else None,
            upstream_code=upstream_code if isinstance(upstream_code, str) else None,
        )
