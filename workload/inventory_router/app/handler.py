"""AWS Lambda entrypoint for the Dynamic Inventory Router."""

import json
import logging
import time
from typing import Any
from uuid import uuid4

from app.config import Settings
from app.exceptions import RouterError
from app.models import error_envelope
from app.repository import RoutingConfigRepository
from app.router import InventoryRouter

_ROUTER_INSTANCE: InventoryRouter | None = None


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "level": record.levelname, "logger": record.name, "message": record.getMessage()}
        extra = getattr(record, "structured_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        return json.dumps(payload, default=str)


def _logger(level: str) -> logging.Logger:
    logger = logging.getLogger("autorecover.inventory_router")
    logger.setLevel(getattr(logging, level, logging.INFO))
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
    logger.propagate = False
    return logger


def create_router(settings: Settings | None = None, dynamodb_client: Any | None = None,
                  lambda_client: Any | None = None) -> InventoryRouter:
    resolved = settings or Settings.from_env()
    repository = RoutingConfigRepository(resolved.routing_table, dynamodb_client=dynamodb_client)
    return InventoryRouter(repository, lambda_client=lambda_client,
                           inventory_a_function=resolved.inventory_a_function,
                           inventory_b_function=resolved.inventory_b_function)


def reset_cached_router() -> None:
    global _ROUTER_INSTANCE
    _ROUTER_INSTANCE = None


def _request_id(context: Any) -> str:
    aws_request_id = getattr(context, "aws_request_id", None)
    return aws_request_id if isinstance(aws_request_id, str) and aws_request_id else f"req-{uuid4().hex[:8]}"


def lambda_handler(event: dict[str, Any], context: Any = None, *,
                   router: InventoryRouter | None = None) -> dict[str, Any]:
    global _ROUTER_INSTANCE
    settings = Settings.from_env()
    logger = _logger(settings.log_level)
    request_id = _request_id(context)
    active_router = router or _ROUTER_INSTANCE
    if active_router is None:
        _ROUTER_INSTANCE = create_router(settings=settings)
        active_router = _ROUTER_INSTANCE

    started = time.perf_counter()
    try:
        response = active_router.route(event)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.info("Inventory request routed", extra={"structured_fields": {
            "request_id": request_id, "status_code": response["status_code"],
            "invocation_outcome": "success", "duration_ms": duration_ms,
        }})
        # Preserve the downstream response, and ensure request_id propagation for error bodies.
        if response["status_code"] >= 400:
            error = response.get("body", {}).get("error")
            if isinstance(error, dict):
                error["request_id"] = request_id
        return response
    except RouterError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning("Inventory routing failed", extra={"structured_fields": {
            "request_id": request_id, "error_code": exc.code, "status_code": exc.status_code,
            "failure_category": exc.failure_category, "invocation_outcome": "failure",
            "duration_ms": duration_ms,
        }})
        return error_envelope(exc.status_code, exc.code, exc.message, request_id, exc.details)
    except Exception:
        logger.exception("Unexpected inventory routing failure", extra={"structured_fields": {
            "request_id": request_id, "error_code": "INTERNAL_SERVER_ERROR",
            "status_code": 500, "failure_category": "unexpected_error",
            "invocation_outcome": "failure",
        }})
        return error_envelope(500, "INTERNAL_SERVER_ERROR", "The inventory router failed unexpectedly",
                              request_id)
