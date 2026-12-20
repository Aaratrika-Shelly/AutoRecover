"""Unit tests for EventBridge CloudWatch Alarm normalization."""

import pytest

from app.config import WorkerSettings
from app.event_normalizer import (
    InvalidMonitoringEventError,
    UnsupportedMonitoringEventError,
    normalize_eventbridge_alarm,
)


def _sample_event(
    *,
    event_id: str = "evt-001",
    alarm_name: str = "autorecover-inventory-a-high-latency",
    state: str = "ALARM",
    previous_state: str = "OK",
    time: str = "2026-12-20T01:30:12Z",
) -> dict:
    return {
        "id": event_id,
        "source": "aws.cloudwatch",
        "detail-type": "CloudWatch Alarm State Change",
        "time": time,
        "detail": {
            "alarmName": alarm_name,
            "state": {
                "value": state,
                "reason": "Threshold Crossed: p95 exceeded 1500ms",
            },
            "previousState": {"value": previous_state},
        },
    }


def test_normalizes_high_latency_alarm_to_canonical_schema() -> None:
    normalized = normalize_eventbridge_alarm(
        _sample_event(), settings=WorkerSettings()
    )
    assert normalized.event_id == "evt-001"
    assert normalized.event_type == "SERVICE_HEALTH_CHANGED"
    assert normalized.source == "aws.cloudwatch"
    assert normalized.root_service == "inventory-a"
    assert normalized.failure_type == "HIGH_LATENCY"
    assert normalized.severity == "HIGH"
    assert normalized.deduplication_key == "inventory-a:HIGH_LATENCY:ALARM:evt-001"
    assert normalized.details["alarm_state"] == "ALARM"
    assert normalized.details["previous_state"] == "OK"
    assert normalized.details["signal_classification"] == "CONFIRMED_ALARM"
    assert normalized.details["requires_failover_evaluation"] is True


def test_distinct_transitions_in_same_minute_have_distinct_dedup_keys() -> None:
    settings = WorkerSettings()
    first_alarm = normalize_eventbridge_alarm(
        _sample_event(event_id="evt-1", state="ALARM", previous_state="OK", time="2026-12-20T01:30:05Z"),
        settings=settings,
    )
    ok_transition = normalize_eventbridge_alarm(
        _sample_event(event_id="evt-2", state="OK", previous_state="ALARM", time="2026-12-20T01:30:25Z"),
        settings=settings,
    )
    second_alarm = normalize_eventbridge_alarm(
        _sample_event(event_id="evt-3", state="ALARM", previous_state="OK", time="2026-12-20T01:30:45Z"),
        settings=settings,
    )
    redelivered_first = normalize_eventbridge_alarm(
        _sample_event(event_id="evt-1", state="ALARM", previous_state="OK", time="2026-12-20T01:30:05Z"),
        settings=settings,
    )

    assert len({first_alarm.deduplication_key, ok_transition.deduplication_key, second_alarm.deduplication_key}) == 3
    assert first_alarm.deduplication_key == redelivered_first.deduplication_key


def test_normalizes_ok_and_insufficient_data_as_non_failure_signals() -> None:
    ok_event = normalize_eventbridge_alarm(
        _sample_event(state="OK", previous_state="ALARM"),
        settings=WorkerSettings(),
    )
    assert ok_event.severity == "LOW"
    assert ok_event.details["alarm_state"] == "OK"
    assert ok_event.details["signal_classification"] == "RECOVERY_SIGNAL"
    assert ok_event.details["requires_failover_evaluation"] is False

    insuff = normalize_eventbridge_alarm(
        _sample_event(
            alarm_name="autorecover-inventory-a-throttling",
            state="INSUFFICIENT_DATA",
            previous_state="OK",
        ),
        settings=WorkerSettings(),
    )
    assert insuff.failure_type == "UNKNOWN"
    assert insuff.severity == "LOW"
    assert insuff.details["alarm_state"] == "INSUFFICIENT_DATA"
    assert insuff.details["signal_classification"] == "MONITORING_SIGNAL"
    assert insuff.details["requires_failover_evaluation"] is False
    assert insuff.details["configured_failure_type"] == "THROTTLING"
    assert insuff.details["configured_severity"] == "HIGH"


def test_infers_rule_from_prefix_and_suffix_for_new_services() -> None:
    normalized = normalize_eventbridge_alarm(
        _sample_event(alarm_name="autorecover-order-service-unavailable"),
        settings=WorkerSettings(),
    )
    assert normalized.root_service == "order-service"
    assert normalized.failure_type == "UNAVAILABLE"
    assert normalized.severity == "CRITICAL"


def test_rejects_malformed_and_unsupported_events() -> None:
    with pytest.raises(InvalidMonitoringEventError):
        normalize_eventbridge_alarm({"source": "aws.s3"}, settings=WorkerSettings())

    with pytest.raises(UnsupportedMonitoringEventError):
        normalize_eventbridge_alarm(
            _sample_event(alarm_name="unrelated-system-alarm"),
            settings=WorkerSettings(),
        )
