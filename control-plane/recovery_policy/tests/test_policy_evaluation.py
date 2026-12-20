"""Tests for deterministic policy matching, eligibility checks, and fallbacks."""

from pydantic import ValidationError
import pytest

from app.evaluator import RecoveryPolicyEvaluator
from app.exceptions import PolicyConfigurationError
from app.models import (
    BlastRadiusContext,
    IncidentContext,
    StandbyEligibility,
)
from tests.conftest import seed_routing_config


def test_active_inventory_a_failure_selects_failover_to_b(
    dynamodb_resource, fake_clock
) -> None:
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
        version=1,
    )
    evaluator = RecoveryPolicyEvaluator.create(
        dynamodb_resource=dynamodb_resource,
        clock=fake_clock,
    )

    decision = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-001",
            root_service="inventory-a",
            failure_type="HIGH_LATENCY",
            severity="HIGH",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="inventory-a",
            is_known_service=True,
            is_active_path=True,
            is_standby_target=False,
            impact_scope="ACTIVE_PATH",
            affected_services=["inventory-router", "order-service"],
        ),
    )

    assert decision.decision_status == "EXECUTABLE"
    assert decision.executable is True
    assert decision.policy_id == "pol-inventory-failover"
    assert decision.action_type == "INVENTORY_FAILOVER"
    assert decision.target_service == "inventory-b"
    assert decision.attempt_number == 1
    assert decision.idempotency_key == "inc-001:INVENTORY_FAILOVER:attempt-1"
    assert decision.recovery_action is not None
    assert decision.recovery_action.status == "REQUESTED"
    assert decision.recovery_action.target_service == "inventory-b"

    # Verify policy evaluation did not mutate routing configuration.
    routing_item = (
        dynamodb_resource.Table("autorecover-routing-config")
        .get_item(Key={"config_id": "inventory-routing"})
        .get("Item")
    )
    assert routing_item["active_inventory"] == "inventory-a"
    assert routing_item["version"] == 1


def test_active_inventory_b_failure_fails_over_to_inventory_a(
    dynamodb_resource, fake_clock
) -> None:
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-b",
        standby_inventory="inventory-a",
        version=2,
    )
    evaluator = RecoveryPolicyEvaluator.create(
        dynamodb_resource=dynamodb_resource,
        clock=fake_clock,
    )

    decision = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-002",
            root_service="inventory-b",
            failure_type="THROTTLING",
            severity="CRITICAL",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="inventory-b",
            is_active_path=True,
            is_standby_target=False,
            impact_scope="ACTIVE_PATH",
            affected_services=["inventory-router", "order-service"],
        ),
    )

    assert decision.executable is True
    assert decision.action_type == "INVENTORY_FAILOVER"
    assert decision.target_service == "inventory-a"


def test_standby_failure_is_suppressed_without_action(
    dynamodb_resource, fake_clock
) -> None:
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
    )
    evaluator = RecoveryPolicyEvaluator.create(
        dynamodb_resource=dynamodb_resource,
        clock=fake_clock,
    )

    decision = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-standby",
            root_service="inventory-b",
            failure_type="HIGH_ERROR_RATE",
            severity="HIGH",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="inventory-b",
            is_active_path=False,
            is_standby_target=True,
            standby_redundancy_lost=True,
            impact_scope="STANDBY_CAPACITY",
            affected_services=[],
        ),
    )

    assert decision.decision_status == "SUPPRESSED"
    assert decision.executable is False
    assert decision.suppression_reason == "ACTION_SKIPPED_STANDBY_FAILURE"
    assert decision.recovery_action is None


def test_ineligible_or_open_breaker_standby_blocks_failover(
    dynamodb_resource, fake_clock
) -> None:
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
        standby_cb_state="CLOSED",
    )
    evaluator = RecoveryPolicyEvaluator.create(
        dynamodb_resource=dynamodb_resource,
        clock=fake_clock,
    )

    unhealthy_decision = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-unhealthy-standby",
            root_service="inventory-a",
            failure_type="HIGH_ERROR_RATE",
            severity="CRITICAL",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="inventory-a",
            is_active_path=True,
            impact_scope="ACTIVE_PATH",
        ),
        standby_eligibility=StandbyEligibility(
            target_service="inventory-b",
            eligible=False,
            reason="Standby health check failed",
        ),
    )
    assert unhealthy_decision.decision_status == "SUPPRESSED"
    assert unhealthy_decision.executable is False
    assert unhealthy_decision.suppression_reason == "ACTION_SKIPPED_STANDBY_UNAVAILABLE"

    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
        standby_cb_state="OPEN",
    )
    open_cb_decision = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-open-standby-cb",
            root_service="inventory-a",
            failure_type="HIGH_LATENCY",
            severity="HIGH",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="inventory-a",
            is_active_path=True,
            impact_scope="ACTIVE_PATH",
        ),
    )
    assert open_cb_decision.decision_status == "SUPPRESSED"
    assert open_cb_decision.executable is False
    assert open_cb_decision.suppression_reason == "ACTION_SKIPPED_STANDBY_UNAVAILABLE"


def test_other_workload_policies_and_no_match_fallback(
    dynamodb_resource, fake_clock
) -> None:
    seed_routing_config(dynamodb_resource)
    evaluator = RecoveryPolicyEvaluator.create(
        dynamodb_resource=dynamodb_resource,
        clock=fake_clock,
    )

    router_dec = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-router",
            root_service="inventory-router",
            failure_type="HIGH_ERROR_RATE",
            severity="HIGH",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="inventory-router",
            is_active_path=True,
            affected_services=["order-service"],
        ),
    )
    assert router_dec.executable is True
    assert router_dec.action_type == "OPEN_CIRCUIT_BREAKER"
    assert router_dec.target_service == "inventory-a"

    order_dec = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-order",
            root_service="order-service",
            failure_type="THROTTLING",
            severity="CRITICAL",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="order-service",
            is_active_path=True,
            affected_services=[],
        ),
    )
    assert order_dec.executable is True
    assert order_dec.action_type == "TRAFFIC_THROTTLING"
    assert order_dec.target_service == "order-service"

    queue_dec = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-queue",
            root_service="payment-queue",
            failure_type="QUEUE_BACKLOG",
            severity="HIGH",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="payment-queue",
            is_active_path=False,
            impact_scope="DECOUPLED_ASYNC",
            affected_services=[],
        ),
    )
    assert queue_dec.executable is True
    assert queue_dec.action_type == "QUEUE_BACKLOG_MITIGATION"

    no_match = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-unknown",
            root_service="unknown-service",
            failure_type="UNKNOWN",
            severity="LOW",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="unknown-service",
            is_known_service=False,
            is_active_path=False,
            impact_scope="UNKNOWN_SERVICE",
        ),
    )
    assert no_match.decision_status == "NO_MATCH"
    assert no_match.executable is False
    assert no_match.suppression_reason == "NO_APPLICABLE_POLICY"


def test_terminal_incident_and_invalid_inputs_and_policy_override(
    dynamodb_resource, fake_clock
) -> None:
    seed_routing_config(dynamodb_resource)
    dynamodb_resource.Table("autorecover-incidents").put_item(
        Item={"incident_id": "inc-done", "status": "RECOVERED"}
    )
    evaluator = RecoveryPolicyEvaluator.create(
        dynamodb_resource=dynamodb_resource,
        clock=fake_clock,
    )

    terminal_dec = evaluator.evaluate(
        incident=IncidentContext(
            incident_id="inc-done",
            root_service="inventory-a",
            failure_type="HIGH_LATENCY",
            severity="HIGH",
        ),
        blast_radius=BlastRadiusContext(
            failed_service="inventory-a",
            is_active_path=True,
        ),
    )
    assert terminal_dec.decision_status == "SUPPRESSED"
    assert terminal_dec.executable is False
    assert terminal_dec.suppression_reason == "ACTION_SKIPPED_TERMINAL_INCIDENT"

    with pytest.raises(ValidationError):
        IncidentContext(
            incident_id="   ",
            root_service="inventory-a",
            failure_type="HIGH_LATENCY",
            severity="HIGH",
        )

    dynamodb_resource.Table("autorecover-policies").put_item(
        Item={
            "policy_id": "pol-inventory-failover",
            "failure_type": "HIGH_LATENCY",
            "target_service": "active-inventory",
            "action_type": "INVENTORY_FAILOVER",
            "max_retries": 5,
            "cooldown_seconds": 15,
            "enabled": True,
        }
    )
    policies = {p.policy_id: p for p in evaluator.repository.list_policies()}
    assert policies["pol-inventory-failover"].max_retries == 5
    assert policies["pol-inventory-failover"].cooldown_seconds == 15

    dynamodb_resource.Table("autorecover-policies").put_item(
        Item={"policy_id": "pol-bad", "failure_type": "INVALID_TYPE"}
    )
    with pytest.raises(PolicyConfigurationError):
        evaluator.repository.list_policies()
