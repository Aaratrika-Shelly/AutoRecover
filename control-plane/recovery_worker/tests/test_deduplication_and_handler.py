"""Integration tests for DynamoDB lease deduplication, handler ingestion, and SAM monitoring."""

from pathlib import Path
import time
import pytest
import yaml

from app.config import WorkerSettings
from app.deduplication import DynamoDBEventDeduplicator
from app.handler import lambda_handler


def _alarm_event(
    *,
    event_id: str = "evt-100",
    alarm_name: str = "autorecover-inventory-a-high-latency",
    state: str = "ALARM",
    previous: str = "OK",
    event_time: str = "2026-12-20T01:35:05Z",
) -> dict:
    return {
        "id": event_id,
        "source": "aws.cloudwatch",
        "detail-type": "CloudWatch Alarm State Change",
        "time": event_time,
        "detail": {
            "alarmName": alarm_name,
            "state": {"value": state, "reason": "Threshold Crossed"},
            "previousState": {"value": previous},
        },
    }


def test_handler_deduplicates_redelivery_and_preserves_distinct_transitions(
    dedup_dynamodb_client, lambda_context
) -> None:
    received = []
    dedup = DynamoDBEventDeduplicator(
        table_name="autorecover-event-dedup",
        ttl_seconds=900,
        lease_seconds=60,
        dynamodb_client=dedup_dynamodb_client,
    )
    settings = WorkerSettings()

    first = lambda_handler(
        _alarm_event(event_id="evt-1", event_time="2026-12-20T01:35:05Z"),
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )
    redelivery = lambda_handler(
        _alarm_event(event_id="evt-1", event_time="2026-12-20T01:35:05Z"),
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )
    recovered_ok = lambda_handler(
        _alarm_event(
            event_id="evt-2",
            state="OK",
            previous="ALARM",
            event_time="2026-12-20T01:35:25Z",
        ),
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )
    retriggered_alarm = lambda_handler(
        _alarm_event(
            event_id="evt-3",
            state="ALARM",
            previous="OK",
            event_time="2026-12-20T01:35:45Z",
        ),
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )

    assert first["status"] == "PROCESSED"
    assert redelivery["status"] == "DUPLICATE_IGNORED"
    assert recovered_ok["status"] == "PROCESSED"
    assert retriggered_alarm["status"] == "PROCESSED"
    assert len(received) == 3
    assert [e.details["alarm_state"] for e in received] == ["ALARM", "OK", "ALARM"]


def test_failed_processing_marks_failed_and_allows_retry_while_active_lease_blocks_concurrent(
    dedup_dynamodb_client, lambda_context
) -> None:
    now = [1_700_000_000.0]
    dedup = DynamoDBEventDeduplicator(
        table_name="autorecover-event-dedup",
        ttl_seconds=900,
        lease_seconds=60,
        dynamodb_client=dedup_dynamodb_client,
        time_fn=lambda: now[0],
    )
    settings = WorkerSettings()
    event = _alarm_event(event_id="evt-retry-1")

    def failing_processor(_):
        raise RuntimeError("Transient DynamoDB error")

    with pytest.raises(RuntimeError, match="Transient DynamoDB error"):
        lambda_handler(
            event,
            lambda_context,
            settings=settings,
            deduplicator=dedup,
            processor=failing_processor,
        )

    item = dedup_dynamodb_client.get_item(
        TableName="autorecover-event-dedup",
        Key={"dedup_key": {"S": "inventory-a:HIGH_LATENCY:ALARM:evt-retry-1"}},
    )["Item"]
    assert item["processing_state"]["S"] == "FAILED"

    # Retry succeeds and marks COMPLETED; subsequent redelivery is ignored.
    received = []
    retry_outcome = lambda_handler(
        event,
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )
    assert retry_outcome["status"] == "PROCESSED"
    assert len(received) == 1

    duplicate_after_success = lambda_handler(
        event,
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )
    assert duplicate_after_success["status"] == "DUPLICATE_IGNORED"
    assert len(received) == 1

    # Simulate an active IN_PROGRESS lease from another concurrent worker.
    inflight_event = _alarm_event(event_id="evt-inflight")
    dedup_dynamodb_client.put_item(
        TableName="autorecover-event-dedup",
        Item={
            "dedup_key": {"S": "inventory-a:HIGH_LATENCY:ALARM:evt-inflight"},
            "processing_state": {"S": "IN_PROGRESS"},
            "lease_owner": {"S": "other-worker"},
            "lease_expires_at": {"N": str(int(now[0]) + 60)},
            "ttl": {"N": str(int(now[0]) + 900)},
        },
    )
    concurrent_dup = lambda_handler(
        inflight_event,
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )
    assert concurrent_dup["status"] == "DUPLICATE_IGNORED"

    # Once the lease expires (crashed worker), retry can take over and succeed.
    now[0] += 61
    recovered = lambda_handler(
        inflight_event,
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )
    assert recovered["status"] == "PROCESSED"
    assert len(received) == 2


def test_expired_dedup_record_allows_reprocessing(
    dedup_dynamodb_client, lambda_context
) -> None:
    dedup_dynamodb_client.put_item(
        TableName="autorecover-event-dedup",
        Item={
            "dedup_key": {"S": "inventory-a:HIGH_LATENCY:ALARM:evt-100"},
            "processing_state": {"S": "COMPLETED"},
            "ttl": {"N": str(int(time.time()) - 10)},
        },
    )
    dedup = DynamoDBEventDeduplicator(
        table_name="autorecover-event-dedup",
        ttl_seconds=900,
        dynamodb_client=dedup_dynamodb_client,
    )
    received = []
    outcome = lambda_handler(
        _alarm_event(),
        lambda_context,
        settings=WorkerSettings(),
        deduplicator=dedup,
        processor=received.append,
    )
    assert outcome["status"] == "PROCESSED"
    assert len(received) == 1


def test_handler_handles_malformed_and_unsupported_events_safely(
    dedup_dynamodb_client, lambda_context
) -> None:
    dedup = DynamoDBEventDeduplicator(
        table_name="autorecover-event-dedup",
        dynamodb_client=dedup_dynamodb_client,
    )
    invalid = lambda_handler(
        {"bad": "payload"}, lambda_context, deduplicator=dedup
    )
    unsupported = lambda_handler(
        _alarm_event(alarm_name="other-app-cpu-high"),
        lambda_context,
        deduplicator=dedup,
    )
    assert invalid["status"] == "INVALID_EVENT"
    assert unsupported["status"] == "IGNORED_UNSUPPORTED"


def test_sam_template_defines_monitoring_alarms_eventbridge_and_dlq() -> None:
    template_path = Path(__file__).resolve().parents[3] / "infrastructure" / "template.yaml"
    tpl = yaml.safe_load(template_path.read_text())
    resources = tpl["Resources"]

    # High-res EMF latency alarm (10s)
    latency_alarm = resources["InventoryAHighLatencyAlarm"]["Properties"]
    assert latency_alarm["Namespace"] == "AutoRecover/Workload"
    assert latency_alarm["Period"] == 10
    assert latency_alarm["ExtendedStatistic"] == "p95"

    # Metric-math error-rate alarms with minimum-request safeguard
    for alarm_id in ("InventoryAHighErrorRateAlarm", "InventoryBHighErrorRateAlarm"):
        error_alarm = resources[alarm_id]["Properties"]
        assert error_alarm["Threshold"] == 20
        metrics_by_id = {m["Id"]: m for m in error_alarm["Metrics"]}
        assert metrics_by_id["errors"]["MetricStat"]["Metric"]["MetricName"] == "OperationErrorCount"
        assert metrics_by_id["requests"]["MetricStat"]["Metric"]["MetricName"] == "RequestCount"
        assert "IF(requests >= 5" in metrics_by_id["error_rate"]["Expression"]
        assert metrics_by_id["error_rate"]["ReturnData"] is True

    assert resources["InventoryAThrottlingAlarm"]["Properties"]["Namespace"] == "AWS/Lambda"
    assert resources["InventoryAErrorsAlarm"]["Properties"]["Namespace"] == "AWS/Lambda"

    # EventBridge -> RecoveryWorker + RetryPolicy + DLQ
    rule = resources["AlarmStateChangeRule"]["Properties"]
    assert rule["EventPattern"]["source"] == ["aws.cloudwatch"]
    assert rule["EventPattern"]["detail-type"] == ["CloudWatch Alarm State Change"]
    assert set(rule["EventPattern"]["detail"]["state"]["value"]) == {
        "ALARM",
        "OK",
        "INSUFFICIENT_DATA",
    }
    target = rule["Targets"][0]
    assert target["RetryPolicy"]["MaximumRetryAttempts"] == 2
    assert "DeadLetterConfig" in target
    assert "MonitoringEventDLQ" in resources
    assert "MonitoringEventDLQPolicy" in resources
    assert "RecoveryWorkerEventBridgePermission" in resources
    worker_props = resources["RecoveryWorkerFunction"]["Properties"]
    assert 30 <= worker_props["Timeout"] <= 60
    assert worker_props["MemorySize"] >= 512
    assert worker_props["Environment"]["Variables"]["LEASE_SECONDS"] == "60"
    assert "WORKLOAD_CHECKOUT_URL" in worker_props["Environment"]["Variables"]
    assert "EventDeduplicationTable" in resources
    assert "PoliciesTable" in resources
    assert "PolicyGuardrailsTable" in resources
