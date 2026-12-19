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
    assert normalized.deduplication_key == "inventory-a:HIGH_LATENCY:ALARM:2026-12-20T01:30"
    assert normalized.details["alarm_state"] == "ALARM"
    assert normalized.details["previous_state"] == "OK"


def test_normalizes_ok_and_insufficient_data_transitions() -> None:
    ok_event = normalize_eventbridge_alarm(
        _sample_event(state="OK", previous_state="ALARM"),
        settings=WorkerSettings(),
    )
    assert ok_event.severity == "LOW"
    assert ok_event.details["alarm_state"] == "OK"

    insuff = normalize_eventbridge_alarm(
        _sample_event(
            alarm_name="autorecover-inventory-a-throttling",
            state="INSUFFICIENT_DATA",
            previous_state="OK",
        ),
        settings=WorkerSettings(),
    )
    assert insuff.failure_type == "THROTTLING"
    assert insuff.details["alarm_state"] == "INSUFFICIENT_DATA"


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
