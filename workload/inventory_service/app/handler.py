"""AWS Lambda handler and structured logging for Inventory Services A and B."""

import json
import logging
import time
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from app.config import Settings
from app.exceptions import InventoryServiceError, ValidationDomainError
from app.metrics import emit_inventory_metrics
from app.models import (
    ConfirmReservationRequest,
    ErrorDetail,
    ErrorEnvelope,
    HealthCheckRequest,
    ReleaseReservationRequest,
    ReserveInventoryRequest,
)
from app.repository import DynamoDBInventoryRepository, utc_now_iso
from app.service import InventoryService

_SERVICE_INSTANCE: InventoryService | None = None


class _JsonFormatter(logging.Formatter):
    """Emit structured single-line JSON logs compatible with CloudWatch Logs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": utc_now_iso(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = getattr(record, "structured_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def _configure_logger(level: str) -> logging.Logger:
    logger = logging.getLogger("autorecover.inventory_service")
    logger.setLevel(getattr(logging, level, logging.INFO))
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
    logger.propagate = False
    return logger


def create_service(
    settings: Settings | None = None,
    dynamodb_client: Any | None = None,
) -> InventoryService:
    """Construct an InventoryService instance with explicit or env settings."""
    resolved_settings = settings or Settings.from_env()
    repository = DynamoDBInventoryRepository(
        inventory_table=resolved_settings.inventory_table,
        reservations_table=resolved_settings.reservations_table,
        dynamodb_client=dynamodb_client,
    )
    return InventoryService(repository=repository, settings=resolved_settings)


def reset_cached_service() -> None:
    """Clear the cached warm-start service (intended for unit tests)."""
    global _SERVICE_INSTANCE
    _SERVICE_INSTANCE = None


def _get_service() -> InventoryService:
    global _SERVICE_INSTANCE
    if _SERVICE_INSTANCE is None:
        _SERVICE_INSTANCE = create_service()
    return _SERVICE_INSTANCE


def _extract_request_id(context: Any) -> str:
    aws_request_id = getattr(context, "aws_request_id", None)
    if isinstance(aws_request_id, str) and aws_request_id:
        return aws_request_id
    return f"req-{uuid4().hex[:8]}"


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    envelope = ErrorEnvelope(
        error=ErrorDetail(
            code=code,
            message=message,
            request_id=request_id,
            details=details or {},
        )
    )
    return {
        "status_code": status_code,
        "body": envelope.model_dump(),
    }


def _dispatch_operation(
    service: InventoryService, event: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(event, dict):
        raise ValidationDomainError("Event payload must be a JSON object")

    operation = event.get("operation")
    try:
        if operation == "reserve":
            req = ReserveInventoryRequest.model_validate(event)
            return service.reserve(req).model_dump()
        if operation == "release":
            req = ReleaseReservationRequest.model_validate(event)
            return service.release(req).model_dump()
        if operation == "confirm":
            req = ConfirmReservationRequest.model_validate(event)
            return service.confirm(req).model_dump()
        if operation == "health_check":
            HealthCheckRequest.model_validate(event)
            return service.health_check().model_dump()
    except ValidationError as exc:
        raise ValidationDomainError(
            "Request payload validation failed",
            details={
                "errors": [
                    {"loc": list(err["loc"]), "msg": err["msg"]}
                    for err in exc.errors()
                ]
            },
        ) from exc

    raise ValidationDomainError(
        "Unsupported or missing operation",
        details={
            "operation": operation,
            "supported_operations": ["reserve", "release", "confirm", "health_check"],
        },
    )


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    service: InventoryService | None = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint shared by Inventory A and Inventory B."""
    active_service = service or _get_service()
    settings = active_service.settings
    logger = _configure_logger(settings.log_level)
    request_id = _extract_request_id(context)
    operation = event.get("operation") if isinstance(event, dict) else None
    started = time.perf_counter()

    base_fields: dict[str, Any] = {
        "service_id": settings.service_id,
        "service_role": settings.service_role,
        "request_id": request_id,
        "operation": operation,
    }
    if isinstance(event, dict):
        if "order_id" in event:
            base_fields["order_id"] = event["order_id"]
        if "reservation_id" in event:
            base_fields["reservation_id"] = event["reservation_id"]

    status_code = 500
    error_code: str | None = "INTERNAL_SERVER_ERROR"
    try:
        body = _dispatch_operation(active_service, event)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        status_code = 200
        error_code = None
        logger.info(
            "Inventory operation succeeded",
            extra={"structured_fields": {**base_fields, "duration_ms": duration_ms}},
        )
        return {"status_code": 200, "body": body}

    except InventoryServiceError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        status_code = exc.status_code
        error_code = exc.code
        logger.warning(
            exc.message,
            extra={
                "structured_fields": {
                    **base_fields,
                    "error_code": exc.code,
                    "status_code": exc.status_code,
                    "duration_ms": duration_ms,
                }
            },
        )
        return _error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            request_id=request_id,
            details=exc.details,
        )

    except Exception:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        status_code = 500
        error_code = "INTERNAL_SERVER_ERROR"
        logger.exception(
            "Unexpected inventory service failure",
            extra={
                "structured_fields": {
                    **base_fields,
                    "error_code": "INTERNAL_SERVER_ERROR",
                    "status_code": 500,
                    "duration_ms": duration_ms,
                }
            },
        )
        return _error_response(
            status_code=500,
            code="INTERNAL_SERVER_ERROR",
            message="An unexpected error occurred",
            request_id=request_id,
        )

    finally:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        emit_inventory_metrics(
            service_id=settings.service_id,
            operation=operation,
            duration_ms=duration_ms,
            status_code=status_code,
            error_code=error_code,
            request_id=request_id,
        )
