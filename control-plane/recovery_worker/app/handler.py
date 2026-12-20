"""Recovery Worker Lambda event ingestion entrypoint."""

from datetime import datetime, timezone
import json
import logging
from typing import Any, Callable
from uuid import uuid4

from pydantic import ValidationError

from app.config import WorkerSettings
from app.deduplication import DynamoDBEventDeduplicator
from app.event_models import (
    IngestionOutcome,
    NormalisedIncidentEvent,
    OperatorRecoveryEvent,
)
from app.event_normalizer import (
    InvalidMonitoringEventError,
    UnsupportedMonitoringEventError,
    normalize_eventbridge_alarm,
)
from app.orchestrator import OrchestrationOutcome, RecoveryOrchestrator

EventProcessor = Callable[[NormalisedIncidentEvent], Any]
_CACHED_ORCHESTRATOR: RecoveryOrchestrator | None = None


def _get_orchestrator(settings: WorkerSettings) -> RecoveryOrchestrator:
    global _CACHED_ORCHESTRATOR
    if _CACHED_ORCHESTRATOR is None:
        _CACHED_ORCHESTRATOR = RecoveryOrchestrator.create(settings=settings)
    return _CACHED_ORCHESTRATOR


def reset_cached_orchestrator() -> None:
    """Clear the cached warm-start orchestrator (intended for unit tests)."""
    global _CACHED_ORCHESTRATOR
    _CACHED_ORCHESTRATOR = None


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


def _handle_operator_event(
    raw_event: dict[str, Any],
    *,
    request_id: str,
    active_settings: WorkerSettings,
    use_cached_orchestrator: bool,
    deduplicator: DynamoDBEventDeduplicator | None,
    orchestrator: RecoveryOrchestrator | None,
    logger: logging.Logger,
) -> dict[str, Any]:
    try:
        op_event = OperatorRecoveryEvent.model_validate(raw_event)
    except ValidationError as exc:
        logger.warning(
            f"Malformed operator recovery event: {exc.errors()[0]['msg']}",
            extra={"structured_fields": {"request_id": request_id, "status": "INVALID_EVENT"}},
        )
        return IngestionOutcome(
            status="INVALID_EVENT",
            reason=f"Malformed operator recovery event: {exc.errors()[0]['msg']}",
        ).model_dump()

    dedup_key = f"operator:{op_event.action_id}:{op_event.idempotency_key}"
    synthetic_norm = NormalisedIncidentEvent(
        event_id=op_event.action_id,
        event_type="SERVICE_HEALTH_CHANGED",
        source=op_event.source,
        occurred_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        root_service=op_event.target_service,
        failure_type="UNKNOWN",
        severity="HIGH",
        deduplication_key=dedup_key,
        details={"alarm_state": "OPERATOR_REQUESTED", "incident_id": op_event.incident_id},
    )

    active_dedup = deduplicator or DynamoDBEventDeduplicator(
        table_name=active_settings.event_dedup_table,
        ttl_seconds=active_settings.dedup_ttl_seconds,
        lease_seconds=active_settings.lease_seconds,
    )
    if not active_dedup.try_acquire_lease(synthetic_norm, lease_owner=request_id):
        return IngestionOutcome(
            status="DUPLICATE_IGNORED",
            event_id=op_event.action_id,
            deduplication_key=dedup_key,
            reason="Duplicate or in-flight operator recovery invocation",
        ).model_dump()

    try:
        active_orchestrator = orchestrator or (
            _get_orchestrator(active_settings)
            if use_cached_orchestrator
            else RecoveryOrchestrator.create(settings=active_settings)
        )
        outcome = active_orchestrator.process_operator_action(op_event)
    except Exception as exc:
        active_dedup.mark_failed(
            dedup_key,
            lease_owner=request_id,
            error_message=str(exc),
        )
        raise

    active_dedup.mark_completed(dedup_key, lease_owner=request_id)
    return IngestionOutcome(
        status="PROCESSED",
        event_id=op_event.action_id,
        deduplication_key=dedup_key,
        orchestration=outcome.model_dump(),
    ).model_dump()


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    settings: WorkerSettings | None = None,
    deduplicator: DynamoDBEventDeduplicator | None = None,
    processor: EventProcessor | None = None,
    orchestrator: RecoveryOrchestrator | None = None,
) -> dict[str, Any]:
    """Ingest, validate, normalize, deduplicate, and orchestrate recovery events."""
    active_settings = settings or WorkerSettings.from_env()
    logger = _configure_logger(active_settings.log_level)
    request_id = getattr(context, "aws_request_id", None) or f"req-{uuid4().hex[:8]}"

    if (
        isinstance(event, dict)
        and event.get("source") == "autorecover.control_plane_api"
        and event.get("detail-type") == "Operator Recovery Action Requested"
    ):
        return _handle_operator_event(
            event,
            request_id=request_id,
            active_settings=active_settings,
            use_cached_orchestrator=settings is None,
            deduplicator=deduplicator,
            orchestrator=orchestrator,
            logger=logger,
        )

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

    orchestration_result: dict[str, Any] | None = None
    try:
        if processor is not None:
            result = processor(normalized)
            if isinstance(result, OrchestrationOutcome):
                orchestration_result = result.model_dump()
        else:
            active_orchestrator = orchestrator or (
                _get_orchestrator(active_settings)
                if settings is None
                else RecoveryOrchestrator.create(settings=active_settings)
            )
            outcome = active_orchestrator.process_event(normalized)
            orchestration_result = outcome.model_dump()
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
        orchestration=orchestration_result,
    ).model_dump()
