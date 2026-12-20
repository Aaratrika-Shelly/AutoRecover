"""Tests for cooldown windows, retry limits, suppressed traceability, and concurrency."""

from concurrent.futures import ThreadPoolExecutor
import threading

import boto3

from app.config import PolicyEngineSettings
from app.evaluator import RecoveryPolicyEvaluator
from app.models import (
    RETRY_COUNTING_ACTION_STATUSES,
    BlastRadiusContext,
    IncidentContext,
)
from app.repository import PolicyHistoryRepository
from tests.conftest import FakeClock, seed_routing_config


class _ThreadSafeClientProxy:
    """Serializes moto in-memory TransactWriteItems calls while keeping race semantics."""

    def __init__(self, client, lock: threading.Lock) -> None:
        self._client = client
        self._lock = lock

    def transact_write_items(self, **kwargs):
        with self._lock:
            return self._client.transact_write_items(**kwargs)

    def __getattr__(self, name: str):
        return getattr(self._client, name)


def test_cooldown_and_retry_limit_and_suppressed_records_excluded_from_retries(
    dynamodb_resource, fake_clock: FakeClock
) -> None:
    seed_routing_config(dynamodb_resource)
    settings = PolicyEngineSettings(default_cooldown_seconds=60, default_max_retries=2)
    evaluator = RecoveryPolicyEvaluator.create(
        dynamodb_resource=dynamodb_resource,
        settings=settings,
        clock=fake_clock,
    )
    incident = IncidentContext(
        incident_id="inc-guard-001",
        root_service="inventory-a",
        failure_type="HIGH_LATENCY",
        severity="HIGH",
    )
    blast = BlastRadiusContext(
        failed_service="inventory-a",
        is_active_path=True,
        affected_services=["inventory-router", "order-service"],
    )

    # Attempt 1 succeeds at t=0s.
    first = evaluator.evaluate(incident=incident, blast_radius=blast)
    assert first.executable is True
    assert first.attempt_number == 1

    # Repeated events inside 60s cooldown are suppressed and do NOT consume retries.
    for offset in (10, 20, 30):
        fake_clock.advance(10)
        suppressed = evaluator.evaluate(incident=incident, blast_radius=blast)
        assert suppressed.decision_status == "SUPPRESSED"
        assert suppressed.executable is False
        assert suppressed.suppression_reason == "ACTION_SKIPPED_COOLDOWN"
        assert suppressed.recovery_action is None

    # After cooldown expires (t=65s), attempt 2 is allowed!
    fake_clock.advance(35)
    second = evaluator.evaluate(incident=incident, blast_radius=blast)
    assert second.executable is True
    assert second.attempt_number == 2

    # Even after the second cooldown expires (t=130s), retry limit (2) blocks attempt 3.
    fake_clock.advance(65)
    third = evaluator.evaluate(incident=incident, blast_radius=blast)
    assert third.decision_status == "SUPPRESSED"
    assert third.executable is False
    assert third.suppression_reason == "ACTION_SKIPPED_RETRY_LIMIT"

    actions = evaluator.repository.list_incident_actions("inc-guard-001")
    executed = [a for a in actions if a.status in RETRY_COUNTING_ACTION_STATUSES]
    rejected = [a for a in actions if a.status == "REJECTED"]
    assert len(executed) == 2
    assert len(rejected) == 4


def test_global_routing_cooldown_suppresses_failover(
    dynamodb_resource, fake_clock: FakeClock
) -> None:
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
        cooldown_until="2026-12-20T12:05:00Z",
    )
    evaluator = RecoveryPolicyEvaluator.create(
        dynamodb_resource=dynamodb_resource,
        clock=fake_clock,
    )

    decision = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-routing-cd",
            root_service="inventory-a",
            failure_type="HIGH_LATENCY",
            severity="HIGH",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="inventory-a",
            is_active_path=True,
        ),
    )
    assert decision.decision_status == "SUPPRESSED"
    assert decision.executable is False
    assert decision.suppression_reason == "ACTION_SKIPPED_COOLDOWN"


def test_concurrent_evaluations_cannot_bypass_guardrails(
    dynamodb_resource, fake_clock: FakeClock
) -> None:
    seed_routing_config(dynamodb_resource)
    settings = PolicyEngineSettings(default_cooldown_seconds=60, default_max_retries=2)
    tx_lock = threading.Lock()
    barrier = threading.Barrier(5)

    def _run_worker():
        resource = boto3.resource("dynamodb", region_name="ap-south-1")
        raw_client = boto3.client("dynamodb", region_name="ap-south-1")
        client = _ThreadSafeClientProxy(raw_client, tx_lock)
        repo = PolicyHistoryRepository(
            dynamodb_resource=resource,
            dynamodb_client=client,
            settings=settings,
        )
        evaluator = RecoveryPolicyEvaluator(
            repository=repo,
            settings=settings,
            clock=fake_clock,
        )
        barrier.wait()
        return evaluator.evaluate(
            incident=IncidentContext(
                incident_id="inc-concurrent",
                root_service="inventory-a",
                failure_type="HIGH_LATENCY",
                severity="HIGH",
            ),
            blast_radius=BlastRadiusContext(
                failed_service="inventory-a",
                is_active_path=True,
                affected_services=["inventory-router", "order-service"],
            ),
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        decisions = list(pool.map(lambda _: _run_worker(), range(5)))

    executable = [d for d in decisions if d.executable]
    suppressed = [d for d in decisions if not d.executable]
    assert len(executable) == 1
    assert len(suppressed) == 4
    assert all(d.suppression_reason == "ACTION_SKIPPED_COOLDOWN" for d in suppressed)

    repo = PolicyHistoryRepository(dynamodb_resource=dynamodb_resource, settings=settings)
    assert repo.count_executed_attempts("inc-concurrent", "INVENTORY_FAILOVER") == 1
    guardrail = repo.get_guardrail_state("incident:inc-concurrent:INVENTORY_FAILOVER")
    assert guardrail is not None
    assert guardrail.executed_attempts == 1


def test_concurrent_race_on_retry_limit_zero_cooldown(
    dynamodb_resource, fake_clock: FakeClock
) -> None:
    seed_routing_config(dynamodb_resource)
    settings = PolicyEngineSettings(default_cooldown_seconds=0, default_max_retries=1)
    tx_lock = threading.Lock()
    barrier = threading.Barrier(4)

    def _run_worker():
        resource = boto3.resource("dynamodb", region_name="ap-south-1")
        raw_client = boto3.client("dynamodb", region_name="ap-south-1")
        client = _ThreadSafeClientProxy(raw_client, tx_lock)
        repo = PolicyHistoryRepository(
            dynamodb_resource=resource,
            dynamodb_client=client,
            settings=settings,
        )
        evaluator = RecoveryPolicyEvaluator(
            repository=repo,
            settings=settings,
            clock=fake_clock,
        )
        barrier.wait()
        return evaluator.evaluate(
            incident=IncidentContext(
                incident_id="inc-race-limit",
                root_service="inventory-a",
                failure_type="HIGH_LATENCY",
                severity="HIGH",
            ),
            blast_radius=BlastRadiusContext(
                failed_service="inventory-a",
                is_active_path=True,
            ),
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        decisions = list(pool.map(lambda _: _run_worker(), range(4)))

    executable = [d for d in decisions if d.executable]
    suppressed = [d for d in decisions if not d.executable]
    assert len(executable) == 1
    assert len(suppressed) == 3
    assert all(d.suppression_reason == "ACTION_SKIPPED_RETRY_LIMIT" for d in suppressed)
