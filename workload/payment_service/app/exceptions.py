"""Domain exceptions for Payment Service error handling and retry policies."""

from typing import Any


class PaymentServiceError(Exception):
    """Base exception carrying structured error metadata and retry semantics."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details or {}


class PaymentValidationError(PaymentServiceError):
    """Raised when an incoming SQS payment message fails JSON or schema validation."""

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="VALIDATION_ERROR",
            message=message,
            retryable=False,
            details=details,
        )


class OrderNotFoundError(PaymentServiceError):
    """Raised when the referenced order_id does not exist in autorecover-orders."""

    def __init__(self, order_id: str) -> None:
        super().__init__(
            code="NOT_FOUND",
            message=f"Order not found: {order_id}",
            retryable=True,
            details={"order_id": order_id},
        )


class OrderStateConflictError(PaymentServiceError):
    """Raised when an order cannot transition to the requested payment state."""

    def __init__(
        self,
        order_id: str,
        current_status: str,
        target_status: str,
    ) -> None:
        super().__init__(
            code="STATE_CONFLICT",
            message=(
                f"Cannot transition order {order_id} "
                f"from {current_status} to {target_status}"
            ),
            retryable=False,
            details={
                "order_id": order_id,
                "current_status": current_status,
                "target_status": target_status,
            },
        )


class ReservationIntegrationError(PaymentServiceError):
    """Raised when Inventory Service confirm/release fails."""

    def __init__(
        self,
        *,
        operation: str,
        reservation_id: str,
        message: str,
        retryable: bool = True,
        status_code: int | None = None,
        upstream_code: str | None = None,
    ) -> None:
        details: dict[str, Any] = {
            "operation": operation,
            "reservation_id": reservation_id,
        }
        if status_code is not None:
            details["status_code"] = status_code
        if upstream_code is not None:
            details["upstream_code"] = upstream_code
        super().__init__(
            code="RESERVATION_OPERATION_FAILED",
            message=message,
            retryable=retryable,
            details=details,
        )
