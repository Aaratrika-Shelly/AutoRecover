"""Request ID propagation and structured JSON access logging middleware."""

from datetime import datetime, timezone
import json
import logging
import re
import time
from typing import Any
from uuid import uuid4

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as RFC 3339 / ISO 8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class JsonLogFormatter(logging.Formatter):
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


def configure_logger(level: str) -> logging.Logger:
    """Configure the structured JSON logger for the Control-Plane API."""
    logger = logging.getLogger("autorecover.control_plane_api")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        logger.addHandler(handler)
    logger.propagate = False
    return logger


def extract_request_id(request: Request) -> str:
    """Reuse a safe incoming X-Request-ID or generate a compact request ID."""
    incoming = request.headers.get("X-Request-ID", "").strip()
    if incoming and _SAFE_REQUEST_ID_RE.match(incoming):
        return incoming
    return f"req-{uuid4().hex[:8]}"


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Attach request_id to request.state and emit structured access logs."""

    def __init__(self, app: Any, logger: logging.Logger) -> None:
        super().__init__(app)
        self._logger = logger

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        request_id = extract_request_id(request)
        request.state.request_id = request_id
        started = time.perf_counter()

        response = await call_next(request)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers["X-Request-ID"] = request_id

        self._logger.info(
            "HTTP request completed",
            extra={
                "structured_fields": {
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                }
            },
        )
        return response
