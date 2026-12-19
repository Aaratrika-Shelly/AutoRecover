"""Integration tests for DynamoDB deduplication, handler ingestion, and SAM monitoring."""

from pathlib import Path
import time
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
) -> dict:
    return {
        "id": event_id,
        "source": "aws.cloudwatch",
        "detail-type": "CloudWatch Alarm State Change",
        "time": "2026-12-20T01:35:05Z",
        "detail": {
            "alarmName": alarm_name,
            "state": {"value": state, "reason": "Threshold Crossed"},
            "previousState": {"value": previous},
        },
    }


def test_handler_processes_once_and_ignores_duplicate_deliveries(
    dedup_dynamodb_client, lambda_context
) -> None:
    received = []
    dedup = DynamoDBEventDeduplicator(
        table_name="autorecover-event-dedup",
        ttl_seconds=900,
        dynamodb_client=dedup_dynamodb_client,
    )
    settings = WorkerSettings()

    first = lambda_handler(
        _alarm_event(event_id="evt-1"),
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )
    duplicate = lambda_handler(
        _alarm_event(event_id="evt-2"),
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )
    recovered_ok = lambda_handler(
        _alarm_event(event_id="evt-3", state="OK", previous="ALARM"),
        lambda_context,
        settings=settings,
        deduplicator=dedup,
        processor=received.append,
    )

    assert first["status"] == "PROCESSED"
    assert duplicate["status"] == "DUPLICATE_IGNORED"
    assert recovered_ok["status"] == "PROCESSED"
    assert len(received) == 2
    assert received[0].root_service == "inventory-a"
    assert received[0].details["alarm_state"] == "ALARM"
    assert received[1].details["alarm_state"] == "OK"


def test_expired_dedup_record_allows_reprocessing(
    dedup_dynamodb_client, lambda_context
) -> None:
    dedup_dynamodb_client.put_item(
        TableName="autorecover-event-dedup",
        Item={
            "dedup_key": {"S": "inventory-a:HIGH_LATENCY:ALARM:2026-12-20T01:35"},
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

    # High-res EMF alarms (10s) and AWS/Lambda alarms
    latency_alarm = resources["InventoryAHighLatencyAlarm"]["Properties"]
    assert latency_alarm["Namespace"] == "AutoRecover/Workload"
    assert latency_alarm["Period"] == 10
    assert latency_alarm["ExtendedStatistic"] == "p95"

    error_alarm = resources["InventoryAHighErrorRateAlarm"]["Properties"]
    assert error_alarm["Namespace"] == "AutoRecover/Workload"
    assert error_alarm["Period"] == 10

    assert resources["InventoryAThrottlingAlarm"]["Properties"]["Namespace"] == "AWS/Lambda"
    assert resources["InventoryAErrorsAlarm"]["Properties"]["Namespace"] == "AWS/Lambda"
    assert "InventoryBHighErrorRateAlarm" in resources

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
    assert resources["RecoveryWorkerFunction"]["Properties"]["Timeout"] == 30
    assert "EventDeduplicationTable" in resources
