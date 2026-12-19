"""Domain exceptions mapped to the unified AutoRecover error envelope."""

from typing import Any


class InventoryServiceError(Exception):
    """Base exception carrying HTTP-equivalent status and error envelope fields."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


class ValidationDomainError(InventoryServiceError):
    """Raised when an incoming Lambda payload fails validation."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            status_code=422,
            code="VALIDATION_ERROR",
            message=message,
            details=details,
        )


class InsufficientInventoryError(InventoryServiceError):
    """Raised when requested stock exceeds available_qty or SKU is missing."""

    def __init__(self, sku: str, message: str | None = None) -> None:
        super().__init__(
            status_code=409,
            code="INSUFFICIENT_INVENTORY",
            message=message or f"Requested quantity is not available for SKU: {sku}",
            details={"sku": sku},
        )


class IdempotencyConflictError(InventoryServiceError):
    """Raised when an idempotency key or order ID is reused with conflicting data."""

    def __init__(
        self,
        message: str = "Idempotency key was reused with conflicting payload",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            status_code=409,
            code="IDEMPOTENCY_CONFLICT",
            message=message,
            details=details,
        )


class ReservationStateConflictError(InventoryServiceError):
    """Raised when a reservation transition is invalid for its current status."""

    def __init__(
        self,
        reservation_id: str,
        current_status: str,
        target_status: str,
    ) -> None:
        super().__init__(
            status_code=409,
            code="STATE_CONFLICT",
            message=(
                f"Cannot transition reservation {reservation_id} "
                f"from {current_status} to {target_status}"
            ),
            details={
                "reservation_id": reservation_id,
                "current_status": current_status,
                "target_status": target_status,
            },
        )


class ReservationNotFoundError(InventoryServiceError):
    """Raised when the referenced reservation_id does not exist."""

    def __init__(self, reservation_id: str) -> None:
        super().__init__(
            status_code=404,
            code="NOT_FOUND",
            message=f"Reservation not found: {reservation_id}",
            details={"reservation_id": reservation_id},
        )
