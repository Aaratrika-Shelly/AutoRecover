"""End-to-end orchestration, failover, concurrency, and verification tests (Issue #15)."""

from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

import boto3
from moto import mock_aws
import pytest
import yaml

from app.config import WorkerSettings
from app.deduplication import DynamoDBEventDeduplicator
from app.handler import lambda_handler, reset_cached_orchestrator
from app.orchestrator import RecoveryOrchestrator
from app.repositories import ControlPlaneStateRepository


class FakeClock:
    def __init__(self, initial: datetime | None = None) -> None:
        self.current = initial or datetime(2026, 12, 20, 18, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: int) -> datetime:
        self.current = self.current + timedelta(seconds=seconds)
        return self.current


class FakeLambdaClient:
    """Simulates Lambda Invoke for Inventory A/B health_check."""

    def __init__(self, responses: dict[str, dict[str, Any]] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def invoke(
        self,
        *,
        FunctionName: str,
        InvocationType: str,
        Payload: bytes,
    ) -> dict[str, Any]:
        payload_dict = json.loads(Payload.decode("utf-8"))
        self.calls.append((FunctionName, payload_dict))
        if FunctionName in self.responses:
            entry = self.responses[FunctionName]
            if isinstance(entry, Exception):
                raise entry
            if entry.get("FunctionError"):
                return {"FunctionError": entry["FunctionError"]}
            raw = json.dumps(entry).encode("utf-8")
            return {"Payload": io.BytesIO(raw)}

        service_id = "inventory-b" if "inventory-b" in FunctionName else "inventory-a"
        body = {
            "status_code": 200,
            "body": {
                "status": "healthy",
                "service": service_id,
                "timestamp": "2026-12-20T18:00:01Z",
            },
        }
        return {"Payload": io.BytesIO(json.dumps(body).encode("utf-8"))}


def _alarm_event(
    *,
    event_id: str = "evt-100",
    alarm_name: str = "autorecover-inventory-a-high-latency",
    state: str = "ALARM",
    previous: str = "OK",
    event_time: str = "2026-12-20T18:00:00Z",
) -> dict[str, Any]:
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


def _create_all_control_plane_tables(client: Any, resource: Any) -> None:
    client.create_table(
        TableName="autorecover-event-dedup",
        AttributeDefinitions=[{"AttributeName": "dedup_key", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "dedup_key", "KeyType": "HASH"}],
        BillingMode="PAY_PER_REQUEST",
    )
    resource.create_table(
        TableName="autorecover-routing-config",
        AttributeDefinitions=[{"AttributeName": "config_id", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "config_id", "KeyType": "HASH"}],
        BillingMode="PAY_PER_REQUEST",
    )
    resource.create_table(
        TableName="autorecover-incidents",
        AttributeDefinitions=[
            {"AttributeName": "incident_id", "AttributeType": "S"},
            {"AttributeName": "status", "AttributeType": "S"},
            {"AttributeName": "updated_at", "AttributeType": "S"},
        ],
        KeySchema=[{"AttributeName": "incident_id", "KeyType": "HASH"}],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "gsi-status-updated",
                "KeySchema": [
                    {"AttributeName": "status", "KeyType": "HASH"},
                    {"AttributeName": "updated_at", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    resource.create_table(
        TableName="autorecover-audit-logs",
        AttributeDefinitions=[
            {"AttributeName": "incident_id", "AttributeType": "S"},
            {"AttributeName": "occurred_at#audit_id", "AttributeType": "S"},
        ],
        KeySchema=[
            {"AttributeName": "incident_id", "KeyType": "HASH"},
            {"AttributeName": "occurred_at#audit_id", "KeyType": "RANGE"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    resource.create_table(
        TableName="autorecover-recovery-actions",
        AttributeDefinitions=[
            {"AttributeName": "action_id", "AttributeType": "S"},
            {"AttributeName": "incident_id", "AttributeType": "S"},
            {"AttributeName": "requested_at", "AttributeType": "S"},
        ],
        KeySchema=[{"AttributeName": "action_id", "KeyType": "HASH"}],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "gsi-incident-id",
                "KeySchema": [
                    {"AttributeName": "incident_id", "KeyType": "HASH"},
                    {"AttributeName": "requested_at", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    resource.create_table(
        TableName="autorecover-policies",
        AttributeDefinitions=[{"AttributeName": "policy_id", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "policy_id", "KeyType": "HASH"}],
        BillingMode="PAY_PER_REQUEST",
    )
    resource.create_table(
        TableName="autorecover-policy-guardrails",
        AttributeDefinitions=[{"AttributeName": "guardrail_key", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "guardrail_key", "KeyType": "HASH"}],
        BillingMode="PAY_PER_REQUEST",
    )


def _seed_routing(
    resource: Any,
    *,
    active_inventory: str = "inventory-a",
    standby_inventory: str = "inventory-b",
    active_incident_id: str | None = None,
    lock_expires_at: str | None = None,
    cooldown_until: str | None = None,
    version: int = 1,
) -> None:
    resource.Table("autorecover-routing-config").put_item(
        Item={
            "config_id": "inventory-routing",
            "active_inventory": active_inventory,
            "standby_inventory": standby_inventory,
            "targets": {
                "inventory-a": {
                    "circuit_breaker_state": "CLOSED",
                    "failure_count": 0,
                    "opened_at": None,
                    "cooldown_until": None,
                },
                "inventory-b": {
                    "circuit_breaker_state": "CLOSED",
                    "failure_count": 0,
                    "opened_at": None,
                    "cooldown_until": None,
                },
            },
            "active_incident_id": active_incident_id,
            "lock_expires_at": lock_expires_at,
            "cooldown_until": cooldown_until,
            "version": version,
            "updated_at": "2026-12-20T17:55:00Z",
            "updated_by": "bootstrap",
            "reason": "Initial routing",
        }
    )


@pytest.fixture
def env_setup(aws_credentials: None):
    reset_cached_orchestrator()
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        _create_all_control_plane_tables(client, resource)
        _seed_routing(resource)
        settings = WorkerSettings(
            aws_region="us-east-1",
            workload_checkout_url="https://workload.example.com/Prod/api/v1/checkout",
            default_cooldown_seconds=60,
            default_max_retries=2,
        )
        dedup = DynamoDBEventDeduplicator(
            table_name=settings.event_dedup_table,
            dynamodb_client=client,
        )
        yield SimpleNamespace(
            client=client,
            resource=resource,
            settings=settings,
            dedup=dedup,
            context=SimpleNamespace(aws_request_id="req-orch-001"),
        )


def test_successful_inventory_failover_and_checkout_verification(env_setup) -> None:
    clock = FakeClock()
    fake_lambda = FakeLambdaClient()
    http_calls: list[tuple[str, dict[str, Any], float]] = []

    def fake_http_post(url: str, payload: dict[str, Any], timeout: float):
        http_calls.append((url, payload, timeout))
        return 202, {
            "order_id": "order-verify-001",
            "status": "PENDING_PAYMENT",
            "reservation_id": "res-verify-001",
            "message": "Order accepted",
        }

    orchestrator = RecoveryOrchestrator.create(
        settings=env_setup.settings,
        dynamodb_resource=env_setup.resource,
        dynamodb_client=env_setup.client,
        lambda_client=fake_lambda,
        http_post=fake_http_post,
        clock=clock,
    )

    outcome = lambda_handler(
        _alarm_event(event_id="evt-failover-1"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )

    assert outcome["status"] == "PROCESSED"
    orch = outcome["orchestration"]
    assert orch["status"] == "RECOVERED"
    assert orch["action_type"] == "INVENTORY_FAILOVER"
    assert orch["target_service"] == "inventory-b"
    assert orch["verification_passed"] is True

    # Routing flipped conditionally, primary breaker opened, and lock released
    routing = env_setup.resource.Table("autorecover-routing-config").get_item(
        Key={"config_id": "inventory-routing"}
    )["Item"]
    assert routing["active_inventory"] == "inventory-b"
    assert routing["standby_inventory"] == "inventory-a"
    assert routing["targets"]["inventory-a"]["circuit_breaker_state"] == "OPEN"
    assert routing["targets"]["inventory-b"]["circuit_breaker_state"] == "CLOSED"
    assert routing["active_incident_id"] is None
    assert int(routing["version"]) >= 4

    # Incident transitioned through VERIFYING -> RECOVERED with blast radius
    incident_id = orch["incident_id"]
    incident = env_setup.resource.Table("autorecover-incidents").get_item(
        Key={"incident_id": incident_id}
    )["Item"]
    assert incident["status"] == "RECOVERED"
    assert incident["resolved_at"] is not None
    assert set(incident["blast_radius"]) == {"inventory-router", "order-service"}

    # RecoveryAction marked SUCCEEDED
    action = env_setup.resource.Table("autorecover-recovery-actions").get_item(
        Key={"action_id": orch["action_id"]}
    )["Item"]
    assert action["status"] == "SUCCEEDED"
    assert int(action["attempt_number"]) == 1

    # Verification used the configured Workload API Gateway checkout endpoint
    assert len(http_calls) == 1
    assert http_calls[0][0] == "https://workload.example.com/Prod/api/v1/checkout"
    assert http_calls[0][1]["items"] == [{"sku": "SKU-123", "quantity": 1}]

    # Standby health check was invoked on inventory-b
    assert any(
        fn == "autorecover-inventory-b" and payload == {"operation": "health_check"}
        for fn, payload in fake_lambda.calls
    )

    # Audit logs recorded the full lifecycle
    audits = env_setup.resource.Table("autorecover-audit-logs").query(
        KeyConditionExpression=boto3.dynamodb.conditions.Key("incident_id").eq(incident_id)
    )["Items"]
    ops = [a["operation"] for a in audits]
    for expected_op in (
        "INCIDENT_DETECTED",
        "BLAST_RADIUS_ANALYZED",
        "RECOVERY_POLICY_EVALUATED",
        "OPEN_CIRCUIT_BREAKER",
        "STANDBY_HEALTH_CHECK",
        "UPDATE_INVENTORY_ROUTING",
        "POST_RECOVERY_VERIFICATION",
    ):
        assert expected_op in ops

    # Duplicate EventBridge redelivery is ignored and never repeats failover
    dup = lambda_handler(
        _alarm_event(event_id="evt-failover-1"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert dup["status"] == "DUPLICATE_IGNORED"
    assert len(http_calls) == 1


def test_subsequent_standby_alarm_and_cooldown_are_suppressed_without_ping_pong(
    env_setup,
) -> None:
    clock = FakeClock()
    fake_lambda = FakeLambdaClient()

    def ok_post(url: str, payload: dict[str, Any], timeout: float):
        return 202, {
            "order_id": "order-verify-002",
            "status": "PENDING_PAYMENT",
            "reservation_id": "res-verify-002",
        }

    orchestrator = RecoveryOrchestrator.create(
        settings=env_setup.settings,
        dynamodb_resource=env_setup.resource,
        dynamodb_client=env_setup.client,
        lambda_client=fake_lambda,
        http_post=ok_post,
        clock=clock,
    )

    first = lambda_handler(
        _alarm_event(event_id="evt-1"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert first["orchestration"]["status"] == "RECOVERED"

    # Second distinct alarm for inventory-a (now standby) must be suppressed
    clock.advance(5)
    standby_alarm = lambda_handler(
        _alarm_event(
            event_id="evt-2",
            alarm_name="autorecover-inventory-a-throttling",
        ),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert standby_alarm["status"] == "PROCESSED"
    assert standby_alarm["orchestration"]["status"] == "MANUAL_INTERVENTION_REQUIRED"

    # Routing must remain on inventory-b
    routing = env_setup.resource.Table("autorecover-routing-config").get_item(
        Key={"config_id": "inventory-routing"}
    )["Item"]
    assert routing["active_inventory"] == "inventory-b"

    # Alarm on now-active inventory-b while inventory-a breaker is still OPEN
    clock.advance(5)
    standby_open_alarm = lambda_handler(
        _alarm_event(
            event_id="evt-3",
            alarm_name="autorecover-inventory-b-high-error-rate",
        ),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert standby_open_alarm["orchestration"]["status"] == "MANUAL_INTERVENTION_REQUIRED"
    inc3 = standby_open_alarm["orchestration"]["incident_id"]
    actions = env_setup.resource.Table("autorecover-recovery-actions").query(
        IndexName="gsi-incident-id",
        KeyConditionExpression=boto3.dynamodb.conditions.Key("incident_id").eq(inc3),
    )["Items"]
    assert len(actions) == 1
    assert actions[0]["status"] == "REJECTED"
    assert actions[0]["suppression_reason"] == "ACTION_SKIPPED_STANDBY_UNAVAILABLE"
    assert int(actions[0]["attempt_number"]) == 0

    # Even if standby breaker is reset to CLOSED during the 60s global cooldown,
    # failover back to inventory-a is still suppressed by ACTION_SKIPPED_COOLDOWN.
    env_setup.resource.Table("autorecover-routing-config").update_item(
        Key={"config_id": "inventory-routing"},
        UpdateExpression="SET targets.#a.circuit_breaker_state = :closed",
        ExpressionAttributeNames={"#a": "inventory-a"},
        ExpressionAttributeValues={":closed": "CLOSED"},
    )
    clock.advance(5)
    cooldown_alarm = lambda_handler(
        _alarm_event(
            event_id="evt-4",
            alarm_name="autorecover-inventory-b-high-error-rate",
        ),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert cooldown_alarm["orchestration"]["status"] == "MANUAL_INTERVENTION_REQUIRED"
    inc4 = cooldown_alarm["orchestration"]["incident_id"]
    actions4 = env_setup.resource.Table("autorecover-recovery-actions").query(
        IndexName="gsi-incident-id",
        KeyConditionExpression=boto3.dynamodb.conditions.Key("incident_id").eq(inc4),
    )["Items"]
    assert len(actions4) == 1
    assert actions4[0]["status"] == "REJECTED"
    assert actions4[0]["suppression_reason"] == "ACTION_SKIPPED_COOLDOWN"
    assert int(actions4[0]["attempt_number"]) == 0


def test_unhealthy_standby_target_blocks_failover_and_escalates(env_setup) -> None:
    clock = FakeClock()
    fake_lambda = FakeLambdaClient(
        responses={
            "autorecover-inventory-b": {
                "status_code": 503,
                "body": {"error": {"code": "SERVICE_UNAVAILABLE"}},
            }
        }
    )
    http_called = []

    def post_spy(url, payload, timeout):
        http_called.append(url)
        return 202, {"order_id": "should-not-run", "status": "PENDING_PAYMENT"}

    orchestrator = RecoveryOrchestrator.create(
        settings=env_setup.settings,
        dynamodb_resource=env_setup.resource,
        dynamodb_client=env_setup.client,
        lambda_client=fake_lambda,
        http_post=post_spy,
        clock=clock,
    )

    outcome = lambda_handler(
        _alarm_event(event_id="evt-unhealthy-standby"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )

    orch = outcome["orchestration"]
    assert orch["status"] == "MANUAL_INTERVENTION_REQUIRED"
    assert http_called == []

    # Active inventory must NOT flip to unhealthy inventory-b
    routing = env_setup.resource.Table("autorecover-routing-config").get_item(
        Key={"config_id": "inventory-routing"}
    )["Item"]
    assert routing["active_inventory"] == "inventory-a"
    assert routing["targets"]["inventory-a"]["circuit_breaker_state"] == "OPEN"
    assert routing["active_incident_id"] is None

    action = env_setup.resource.Table("autorecover-recovery-actions").get_item(
        Key={"action_id": orch["action_id"]}
    )["Item"]
    assert action["status"] == "FAILED"


def test_failed_verification_does_not_mark_recovered_or_flip_back(env_setup) -> None:
    clock = FakeClock()
    fake_lambda = FakeLambdaClient()
    attempts = 0

    def failing_checkout(url: str, payload: dict[str, Any], timeout: float):
        nonlocal attempts
        attempts += 1
        return 503, {"error": {"code": "SERVICE_UNAVAILABLE", "message": "Down"}}

    orchestrator = RecoveryOrchestrator.create(
        settings=env_setup.settings,
        dynamodb_resource=env_setup.resource,
        dynamodb_client=env_setup.client,
        lambda_client=fake_lambda,
        http_post=failing_checkout,
        clock=clock,
    )

    outcome = lambda_handler(
        _alarm_event(event_id="evt-verify-fail"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )

    orch = outcome["orchestration"]
    assert orch["status"] == "MANUAL_INTERVENTION_REQUIRED"
    assert orch["verification_passed"] is False
    assert attempts == env_setup.settings.verification_max_attempts

    # Routing stays on inventory-b (no ping-pong back to failed inventory-a)
    routing = env_setup.resource.Table("autorecover-routing-config").get_item(
        Key={"config_id": "inventory-routing"}
    )["Item"]
    assert routing["active_inventory"] == "inventory-b"
    assert routing["active_incident_id"] is None

    incident = env_setup.resource.Table("autorecover-incidents").get_item(
        Key={"incident_id": orch["incident_id"]}
    )["Item"]
    assert incident["status"] == "MANUAL_INTERVENTION_REQUIRED"
    assert incident["resolved_at"] is None


def test_lock_contention_and_stale_lock_takeover(env_setup) -> None:
    clock = FakeClock()
    _seed_routing(
        env_setup.resource,
        active_incident_id="inc-other-worker",
        lock_expires_at="2026-12-20T18:00:50Z",
        version=5,
    )
    fake_lambda = FakeLambdaClient()

    def ok_post(url, payload, timeout):
        return 202, {"order_id": "order-takeover", "status": "PENDING_PAYMENT"}

    orchestrator = RecoveryOrchestrator.create(
        settings=env_setup.settings,
        dynamodb_resource=env_setup.resource,
        dynamodb_client=env_setup.client,
        lambda_client=fake_lambda,
        http_post=ok_post,
        clock=clock,
    )

    contended = lambda_handler(
        _alarm_event(event_id="evt-lock-1"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert contended["orchestration"]["status"] == "LOCK_CONTENTION_SKIPPED"

    # Advance past lock expiry -> worker takes over stale lock and recovers
    clock.advance(65)
    recovered = lambda_handler(
        _alarm_event(event_id="evt-lock-2"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert recovered["orchestration"]["status"] == "RECOVERED"


def test_reconcile_interrupted_recovering_incident_and_ok_signal(env_setup) -> None:
    clock = FakeClock()
    fake_lambda = FakeLambdaClient()

    def ok_post(url, payload, timeout):
        return 202, {"order_id": "order-reconcile", "status": "PENDING_PAYMENT"}

    # Pre-seed an interrupted workflow where failover succeeded in routing & action
    # but Lambda timed out before transitioning incident from RECOVERING -> VERIFYING.
    _seed_routing(
        env_setup.resource,
        active_inventory="inventory-b",
        standby_inventory="inventory-a",
        version=4,
    )
    env_setup.resource.Table("autorecover-incidents").put_item(
        Item={
            "incident_id": "inc-interrupted",
            "root_service": "inventory-a",
            "failure_type": "HIGH_LATENCY",
            "severity": "HIGH",
            "status": "RECOVERING",
            "blast_radius": ["inventory-router", "order-service"],
            "recovery_action_id": "act-interrupted",
            "retry_count": 1,
            "detected_at": "2026-12-20T17:58:00Z",
            "updated_at": "2026-12-20T17:59:00Z",
            "resolved_at": None,
        }
    )
    env_setup.resource.Table("autorecover-recovery-actions").put_item(
        Item={
            "action_id": "act-interrupted",
            "incident_id": "inc-interrupted",
            "policy_id": "pol-inventory-failover",
            "action_type": "INVENTORY_FAILOVER",
            "target_service": "inventory-b",
            "status": "SUCCEEDED",
            "attempt_number": 1,
            "idempotency_key": "inc-interrupted:INVENTORY_FAILOVER:attempt-1",
            "requested_at": "2026-12-20T17:58:30Z",
            "started_at": "2026-12-20T17:58:30Z",
            "completed_at": "2026-12-20T17:58:35Z",
            "message": "Failover completed",
        }
    )

    orchestrator = RecoveryOrchestrator.create(
        settings=env_setup.settings,
        dynamodb_resource=env_setup.resource,
        dynamodb_client=env_setup.client,
        lambda_client=fake_lambda,
        http_post=ok_post,
        clock=clock,
    )

    # First test OK signal while still non-terminal: records audit without forcing RECOVERED
    ok_res = lambda_handler(
        _alarm_event(event_id="evt-ok-1", state="OK", previous="ALARM"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert ok_res["orchestration"]["status"] == "OK_SIGNAL_RECORDED"
    still_recovering = env_setup.resource.Table("autorecover-incidents").get_item(
        Key={"incident_id": "inc-interrupted"}
    )["Item"]
    assert still_recovering["status"] == "RECOVERING"

    # Now ALARM event reconciles interrupted workflow -> VERIFYING -> RECOVERED
    reconciled = lambda_handler(
        _alarm_event(event_id="evt-reconcile-1"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert reconciled["orchestration"]["status"] == "RECOVERED"
    assert reconciled["orchestration"]["incident_id"] == "inc-interrupted"


def test_insufficient_data_signal_ignored_without_creating_incident(env_setup) -> None:
    clock = FakeClock()
    orchestrator = RecoveryOrchestrator.create(
        settings=env_setup.settings,
        dynamodb_resource=env_setup.resource,
        dynamodb_client=env_setup.client,
        lambda_client=FakeLambdaClient(),
        clock=clock,
    )
    outcome = lambda_handler(
        _alarm_event(event_id="evt-insuff", state="INSUFFICIENT_DATA", previous="OK"),
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert outcome["status"] == "PROCESSED"
    assert outcome["orchestration"]["status"] == "IGNORED_MONITORING_SIGNAL"
    assert env_setup.resource.Table("autorecover-incidents").scan()["Count"] == 0


def test_routing_version_conflict_releases_dedup_and_lock(env_setup) -> None:
    clock = FakeClock()
    repo = ControlPlaneStateRepository(
        dynamodb_resource=env_setup.resource,
        settings=env_setup.settings,
    )

    class RacingRepo(ControlPlaneStateRepository):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self._race_armed = False

        def open_circuit_breaker(self, **kwargs):
            self._race_armed = True
            return super().open_circuit_breaker(**kwargs)

        def get_routing_config(self):
            snapshot = super().get_routing_config()
            if self._race_armed and snapshot is not None:
                self._race_armed = False
                # Bump version in DynamoDB after snapshot read to trigger real ConditionalCheckFailedException
                self.routing_table.update_item(
                    Key={"config_id": "inventory-routing"},
                    UpdateExpression="SET version = version + :one",
                    ExpressionAttributeValues={":one": 1},
                )
            return snapshot

    racing_repo = RacingRepo(
        dynamodb_resource=env_setup.resource,
        settings=env_setup.settings,
    )
    base_orch = RecoveryOrchestrator.create(
        settings=env_setup.settings,
        dynamodb_resource=env_setup.resource,
        dynamodb_client=env_setup.client,
        lambda_client=FakeLambdaClient(),
        clock=clock,
    )
    racing_orch = RecoveryOrchestrator(
        settings=env_setup.settings,
        state_repo=racing_repo,
        blast_analyzer=base_orch._blast_analyzer,
        policy_evaluator=base_orch._policy_evaluator,
        health_checker=base_orch._health_checker,
        verifier=base_orch._verifier,
        clock=clock,
    )

    with pytest.raises(Exception):
        lambda_handler(
            _alarm_event(event_id="evt-race"),
            env_setup.context,
            settings=env_setup.settings,
            deduplicator=env_setup.dedup,
            orchestrator=racing_orch,
        )

    dedup_item = env_setup.client.get_item(
        TableName="autorecover-event-dedup",
        Key={"dedup_key": {"S": "inventory-a:HIGH_LATENCY:ALARM:evt-race"}},
    )["Item"]
    assert dedup_item["processing_state"]["S"] == "FAILED"

    routing = repo.get_routing_config()
    assert routing is not None
    assert routing.get("active_incident_id") is None


def test_sam_entrypoint_and_template_worker_permissions() -> None:
    cp_root = Path(__file__).resolve().parents[2]
    if str(cp_root) not in sys.path:
        sys.path.insert(0, str(cp_root))
    import recovery_worker_lambda  # noqa: WPS433

    assert callable(recovery_worker_lambda.lambda_handler)

    template_path = Path(__file__).resolve().parents[3] / "infrastructure" / "template.yaml"
    loader = yaml.SafeLoader
    raw_text = template_path.read_text(encoding="utf-8")
    # Reuse the CloudFormation-aware loader pattern from existing tests
    from tests.test_deduplication_and_handler import _alarm_event as _unused  # noqa: F401

    class _CFNLoader(yaml.SafeLoader):
        pass

    _CFNLoader.add_constructor("!Ref", lambda l, n: {"Ref": l.construct_scalar(n)})
    _CFNLoader.add_constructor(
        "!GetAtt",
        lambda l, n: {
            "Fn::GetAtt": l.construct_scalar(n).split(".", 1)
            if isinstance(n, yaml.ScalarNode)
            else l.construct_sequence(n)
        },
    )
    _CFNLoader.add_constructor("!Sub", lambda l, n: {"Fn::Sub": l.construct_scalar(n)})

    tpl = yaml.load(raw_text, Loader=_CFNLoader)
    worker = tpl["Resources"]["RecoveryWorkerFunction"]["Properties"]
    assert worker["CodeUri"] == "../control-plane/"
    assert worker["Handler"] == "recovery_worker_lambda.lambda_handler"
    assert 30 <= worker["Timeout"] <= 60
    assert worker["MemorySize"] >= 512

    env_vars = worker["Environment"]["Variables"]
    assert env_vars["WORKLOAD_CHECKOUT_URL"] == {
        "Fn::Sub": "https://${ServerlessRestApi}.execute-api.${AWS::Region}.amazonaws.com/Prod/api/v1/checkout"
    }
    assert env_vars["POLICIES_TABLE"] == {"Ref": "PoliciesTable"}
    assert env_vars["GUARDRAILS_TABLE"] == {"Ref": "PolicyGuardrailsTable"}

    statements = {stmt["Sid"]: stmt for stmt in worker["Policies"][0]["Statement"]}
    assert statements["AppendOnlyAuditLogs"]["Action"] == ["dynamodb:PutItem"]
    assert "dynamodb:DeleteItem" not in statements["AppendOnlyAuditLogs"]["Action"]
    assert statements["StandbyHealthCheckInvoke"]["Action"] == ["lambda:InvokeFunction"]


def test_operator_recovery_event_executes_failover_and_verification(env_setup) -> None:
    clock = FakeClock()
    fake_lambda = FakeLambdaClient()

    def ok_post(url: str, payload: dict[str, Any], timeout: float):
        return 202, {
            "order_id": "order-op-verify-1",
            "status": "PENDING_PAYMENT",
            "reservation_id": "res-op-1",
        }

    env_setup.resource.Table("autorecover-incidents").put_item(
        Item={
            "incident_id": "inc-op-worker-1",
            "root_service": "inventory-a",
            "failure_type": "HIGH_LATENCY",
            "severity": "HIGH",
            "status": "DIAGNOSING",
            "blast_radius": ["inventory-router", "order-service"],
            "recovery_action_id": None,
            "retry_count": 0,
            "detected_at": "2026-12-20T17:58:00Z",
            "updated_at": "2026-12-20T17:59:00Z",
            "resolved_at": None,
        }
    )
    env_setup.resource.Table("autorecover-recovery-actions").put_item(
        Item={
            "action_id": "act-op-worker-1",
            "incident_id": "inc-op-worker-1",
            "policy_id": "pol-inventory-failover",
            "action_type": "INVENTORY_FAILOVER",
            "target_service": "inventory-b",
            "status": "REQUESTED",
            "attempt_number": 1,
            "idempotency_key": "inc-op-worker-1:INVENTORY_FAILOVER:attempt-1",
            "operator_idempotency_key": "manual-op-1",
            "requested_at": "2026-12-20T17:59:30Z",
            "message": "Operator requested failover",
        }
    )

    orchestrator = RecoveryOrchestrator.create(
        settings=env_setup.settings,
        dynamodb_resource=env_setup.resource,
        dynamodb_client=env_setup.client,
        lambda_client=fake_lambda,
        http_post=ok_post,
        clock=clock,
    )

    outcome = lambda_handler(
        {
            "source": "autorecover.control_plane_api",
            "detail-type": "Operator Recovery Action Requested",
            "action_id": "act-op-worker-1",
            "incident_id": "inc-op-worker-1",
            "action_type": "INVENTORY_FAILOVER",
            "target_service": "inventory-b",
            "idempotency_key": "manual-op-1",
            "requested_by": "operator",
        },
        env_setup.context,
        settings=env_setup.settings,
        deduplicator=env_setup.dedup,
        orchestrator=orchestrator,
    )
    assert outcome["status"] == "PROCESSED"
    assert outcome["orchestration"]["status"] == "RECOVERED"
    assert outcome["orchestration"]["action_id"] == "act-op-worker-1"
    routing = env_setup.resource.Table("autorecover-routing-config").get_item(
        Key={"config_id": "inventory-routing"}
    )["Item"]
    assert routing["active_inventory"] == "inventory-b"
