"""Recovery Worker Lambda event ingestion entrypoint."""

from datetime import datetime, timezone
import json
import logging
from typing import Any, Callable
from uuid import uuid4

from app.config import WorkerSettings
from app.deduplication import DynamoDBEventDeduplicator
from app.event_models import IngestionOutcome, NormalisedIncidentEvent
from app.event_normalizer import (
    InvalidMonitoringEventError,
    UnsupportedMonitoringEventError,
    normalize_eventbridge_alarm,
)

EventProcessor = Callable[[NormalisedIncidentEvent], Any]


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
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
    logger = logging.getLogger("autorecover.recovery_worker")
    logger.setLevel(getattr(logging, level, logging.INFO))
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
    logger.propagate = False
    return logger


def _default_ingestion_processor(event: NormalisedIncidentEvent) -> None:
    """Default downstream sink until Issue #15 attaches full orchestration."""
    logging.getLogger("autorecover.recovery_worker").info(
        "Normalized monitoring event ready for orchestration",
        extra={
            "structured_fields": {
                "event_id": event.event_id,
                "root_service": event.root_service,
                "failure_type": event.failure_type,
                "severity": event.severity,
                "deduplication_key": event.deduplication_key,
            }
        },
    )


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    settings: WorkerSettings | None = None,
    deduplicator: DynamoDBEventDeduplicator | None = None,
    processor: EventProcessor | None = None,
) -> dict[str, Any]:
    """Ingest, validate, normalize, and deduplicate EventBridge alarm events."""
    active_settings = settings or WorkerSettings.from_env()
    logger = _configure_logger(active_settings.log_level)
    request_id = getattr(context, "aws_request_id", None) or f"req-{uuid4().hex[:8]}"

    try:
        normalized = normalize_eventbridge_alarm(event, settings=active_settings)
    except InvalidMonitoringEventError as exc:
        logger.warning(
            str(exc),
            extra={"structured_fields": {"request_id": request_id, "status": "INVALID_EVENT"}},
        )
        return IngestionOutcome(
            status="INVALID_EVENT",
            event_id=event.get("id") if isinstance(event, dict) else None,
            reason=str(exc),
        ).model_dump()
    except UnsupportedMonitoringEventError as exc:
        logger.info(
            str(exc),
            extra={
                "structured_fields": {
                    "request_id": request_id,
                    "status": "IGNORED_UNSUPPORTED",
                }
            },
        )
        return IngestionOutcome(
            status="IGNORED_UNSUPPORTED",
            event_id=event.get("id") if isinstance(event, dict) else None,
            reason=str(exc),
        ).model_dump()

    active_dedup = deduplicator or DynamoDBEventDeduplicator(
        table_name=active_settings.event_dedup_table,
        ttl_seconds=active_settings.dedup_ttl_seconds,
        lease_seconds=active_settings.lease_seconds,
    )

    if not active_dedup.try_acquire_lease(normalized, lease_owner=request_id):
        logger.info(
            "Duplicate or in-flight monitoring event ignored",
            extra={
                "structured_fields": {
                    "request_id": request_id,
                    "event_id": normalized.event_id,
                    "deduplication_key": normalized.deduplication_key,
                    "status": "DUPLICATE_IGNORED",
                }
            },
        )
        return IngestionOutcome(
            status="DUPLICATE_IGNORED",
            event_id=normalized.event_id,
            deduplication_key=normalized.deduplication_key,
            normalized_event=normalized,
            reason="Duplicate or actively leased event within deduplication window",
        ).model_dump()

    active_processor = processor or _default_ingestion_processor
    try:
        active_processor(normalized)
    except Exception as exc:
        logger.error(
            "Downstream event processing failed; releasing deduplication lease for retry",
            extra={
                "structured_fields": {
                    "request_id": request_id,
                    "event_id": normalized.event_id,
                    "deduplication_key": normalized.deduplication_key,
                    "error": str(exc),
                }
            },
        )
        active_dedup.mark_failed(
            normalized.deduplication_key,
            lease_owner=request_id,
            error_message=str(exc),
        )
        raise

    active_dedup.mark_completed(
        normalized.deduplication_key,
        lease_owner=request_id,
    )

    return IngestionOutcome(
        status="PROCESSED",
        event_id=normalized.event_id,
        deduplication_key=normalized.deduplication_key,
        normalized_event=normalized,
    ).model_dump()
