"""Validation and normalization of EventBridge monitoring events."""

from typing import Any
from pydantic import ValidationError

from app.config import AlarmMappingRule, WorkerSettings
from app.event_models import EventBridgeAlarmEvent, NormalisedIncidentEvent


class InvalidMonitoringEventError(ValueError):
    """Raised when an incoming EventBridge payload fails schema validation."""


class UnsupportedMonitoringEventError(ValueError):
    """Raised when a valid event is outside AutoRecover's configured alarm scope."""


_SUFFIX_FAILURE_MAP: tuple[tuple[str, str, str], ...] = (
    ("-high-latency", "HIGH_LATENCY", "HIGH"),
    ("-throttling", "THROTTLING", "HIGH"),
    ("-high-error-rate", "HIGH_ERROR_RATE", "CRITICAL"),
    ("-errors", "HIGH_ERROR_RATE", "HIGH"),
    ("-unavailable", "UNAVAILABLE", "CRITICAL"),
    ("-queue-backlog", "QUEUE_BACKLOG", "HIGH"),
)


def _infer_rule_from_alarm_name(
    alarm_name: str, alarm_prefix: str
) -> AlarmMappingRule | None:
    if not alarm_name.startswith(alarm_prefix):
        return None
    trimmed = alarm_name[len(alarm_prefix) :]
    for suffix, failure_type, severity in _SUFFIX_FAILURE_MAP:
        if trimmed.endswith(suffix) and len(trimmed) > len(suffix):
            root_service = trimmed[: -len(suffix)]
            return AlarmMappingRule(
                root_service=root_service,
                failure_type=failure_type,
                severity=severity,
            )
    return None


def normalize_eventbridge_alarm(
    raw_event: dict[str, Any],
    *,
    settings: WorkerSettings,
) -> NormalisedIncidentEvent:
    """Validate and convert an EventBridge CloudWatch Alarm event to NormalisedIncidentEvent."""
    if not isinstance(raw_event, dict):
        raise InvalidMonitoringEventError("EventBridge event must be a JSON object")

    try:
        parsed = EventBridgeAlarmEvent.model_validate(raw_event)
    except ValidationError as exc:
        raise InvalidMonitoringEventError(
            f"Malformed monitoring event: {exc.errors()[0]['msg']}"
        ) from exc

    alarm_name = parsed.detail.alarmName
    if not alarm_name.startswith(settings.alarm_prefix):
        raise UnsupportedMonitoringEventError(
            f"Alarm '{alarm_name}' does not match prefix '{settings.alarm_prefix}'"
        )

    rule = settings.alarm_mappings.get(alarm_name) or _infer_rule_from_alarm_name(
        alarm_name, settings.alarm_prefix
    )
    if rule is None:
        raise UnsupportedMonitoringEventError(
            f"No mapping configured for alarm '{alarm_name}'"
        )

    alarm_state = parsed.detail.state.value
    previous_state = (
        parsed.detail.previousState.value if parsed.detail.previousState else None
    )

    # INSUFFICIENT_DATA is treated as a non-failure monitoring signal (never confirmed failure).
    if alarm_state == "ALARM":
        failure_type = rule.failure_type
        severity = rule.severity
        signal_classification = "CONFIRMED_ALARM"
        requires_failover_evaluation = True
    elif alarm_state == "OK":
        failure_type = rule.failure_type
        severity = "LOW"
        signal_classification = "RECOVERY_SIGNAL"
        requires_failover_evaluation = False
    else:
        failure_type = "UNKNOWN"
        severity = "LOW"
        signal_classification = "MONITORING_SIGNAL"
        requires_failover_evaluation = False

    # Use stable EventBridge event ID so redeliveries of the same event deduplicate
    # while distinct transitions (e.g., ALARM -> OK -> ALARM within 1 minute) are preserved.
    dedup_key = (
        f"{rule.root_service}:{failure_type}:{alarm_state}:{parsed.id}"
    )

    details: dict[str, Any] = {
        "alarm_name": alarm_name,
        "alarm_state": alarm_state,
        "previous_state": previous_state,
        "signal_classification": signal_classification,
        "requires_failover_evaluation": requires_failover_evaluation,
        "configured_failure_type": rule.failure_type,
        "configured_severity": rule.severity,
        "reason": parsed.detail.state.reason,
    }
    if parsed.detail.configuration:
        details["metrics"] = parsed.detail.configuration.get("metrics", [])

    return NormalisedIncidentEvent(
        event_id=parsed.id,
        event_type="SERVICE_HEALTH_CHANGED",
        source=parsed.source,
        occurred_at=parsed.time,
        root_service=rule.root_service,
        failure_type=failure_type,  # type: ignore[arg-type]
        severity=severity,  # type: ignore[arg-type]
        deduplication_key=dedup_key,
        details=details,
    )
