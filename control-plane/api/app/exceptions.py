"""Domain exceptions mapped to the unified AutoRecover HTTP error envelope."""

from typing import Any


class ApiError(Exception):
    """Base API exception carrying HTTP status and contract error fields."""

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


class BadRequestError(ApiError):
    """Raised for malformed identifiers, parameters, or pagination tokens."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            status_code=400,
            code="BAD_REQUEST",
            message=message,
            details=details,
        )


class InvalidPaginationTokenError(BadRequestError):
    """Raised when an incoming opaque next_token cannot be validated."""

    def __init__(self, message: str = "Invalid pagination token") -> None:
        super().__init__(message=message, details={"parameter": "next_token"})


class UnauthorizedError(ApiError):
    """Raised when authentication credentials are missing or invalid."""

    def __init__(self, message: str = "Authentication credentials are required") -> None:
        super().__init__(
            status_code=401,
            code="UNAUTHORIZED",
            message=message,
        )


class ForbiddenError(ApiError):
    """Raised when authenticated credentials lack required permissions."""

    def __init__(self, message: str = "Operator permissions are required") -> None:
        super().__init__(
            status_code=403,
            code="FORBIDDEN",
            message=message,
        )


class NotFoundError(ApiError):
    """Raised when a requested incident or recovery action does not exist."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            status_code=404,
            code="NOT_FOUND",
            message=message,
            details=details,
        )


class StateConflictError(ApiError):
    """Raised when an operation violates state, policy, or guardrail constraints."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            status_code=409,
            code="STATE_CONFLICT",
            message=message,
            details=details,
        )


class IdempotencyConflictError(ApiError):
    """Raised when an idempotency key is reused with different parameters."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            status_code=409,
            code="IDEMPOTENCY_CONFLICT",
            message=message,
            details=details,
        )


class RepositoryError(ApiError):
    """Raised when DynamoDB reads fail unexpectedly."""

    def __init__(
        self,
        message: str = "Persistence layer is temporarily unavailable",
        status_code: int = 503,
    ) -> None:
        super().__init__(
            status_code=status_code,
            code="SERVICE_UNAVAILABLE" if status_code == 503 else "INTERNAL_SERVER_ERROR",
            message=message,
        )
