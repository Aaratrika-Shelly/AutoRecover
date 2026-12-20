"""Recovery workflow orchestration integrating analysis, policy, failover, and verification."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Callable
from uuid import uuid4

from pydantic import BaseModel

from app.config import WorkerSettings
from app.event_models import NormalisedIncidentEvent, OperatorRecoveryEvent
from app.executor import CheckoutVerifier, StandbyHealthChecker, VerificationOutcome
from app.module_loader import load_control_plane_modules
from app.repositories import (
    ControlPlaneStateRepository,
    TERMINAL_INCIDENT_STATUSES,
    _normalize_dynamo,
)

logger = logging.getLogger("autorecover.recovery_worker")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class OrchestrationOutcome(BaseModel):
    """Structured summary of how the Recovery Worker handled a normalized event."""

    status: str
    incident_id: str | None = None
    action_id: str | None = None
    action_type: str | None = None
    target_service: str | None = None
    verification_passed: bool | None = None
    reason: str = ""


class RecoveryOrchestrator:
    """Coordinates incident tracking, blast-radius analysis, policy evaluation, and failover."""

    def __init__(
        self,
        *,
        settings: WorkerSettings,
        state_repo: ControlPlaneStateRepository,
        blast_analyzer: Any,
        policy_evaluator: Any,
        health_checker: StandbyHealthChecker,
        verifier: CheckoutVerifier,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._state_repo = state_repo
        self._blast_analyzer = blast_analyzer
        self._policy_evaluator = policy_evaluator
        self._health_checker = health_checker
        self._verifier = verifier
        self._clock = clock or _utc_now
        self._cp_modules = load_control_plane_modules()

    @classmethod
    def create(
        cls,
        *,
        settings: WorkerSettings | None = None,
        dynamodb_resource: Any | None = None,
        dynamodb_client: Any | None = None,
        lambda_client: Any | None = None,
        http_post: Any | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> "RecoveryOrchestrator":
        """Construct a production or test-injected RecoveryOrchestrator."""
        resolved_settings = settings or WorkerSettings.from_env()
        cp_modules = load_control_plane_modules()
        dep_mod = cp_modules.dependency_graph
        pol_mod = cp_modules.recovery_policy

        state_repo = ControlPlaneStateRepository(
            dynamodb_resource=dynamodb_resource,
            settings=resolved_settings,
        )

        dep_settings = dep_mod.DependencyGraphSettings(
            routing_table=resolved_settings.routing_table,
            routing_config_id=resolved_settings.routing_config_id,
            aws_region=resolved_settings.aws_region,
            log_level=resolved_settings.log_level,
        )
        _, base_graph = dep_mod.initialize_dependency_graph()
        routing_repo = dep_mod.RoutingConfigRepository(
            dynamodb_resource=dynamodb_resource,
            settings=dep_settings,
        )
        blast_analyzer = dep_mod.BlastRadiusAnalyzer(
            base_graph=base_graph,
            routing_repository=routing_repo,
        )

        pol_settings = pol_mod.PolicyEngineSettings(
            policies_table=resolved_settings.policies_table,
            incidents_table=resolved_settings.incidents_table,
            actions_table=resolved_settings.actions_table,
            guardrails_table=resolved_settings.guardrails_table,
            routing_table=resolved_settings.routing_table,
            routing_config_id=resolved_settings.routing_config_id,
            default_cooldown_seconds=resolved_settings.default_cooldown_seconds,
            default_max_retries=resolved_settings.default_max_retries,
            aws_region=resolved_settings.aws_region,
            log_level=resolved_settings.log_level,
        )
        policy_evaluator = pol_mod.RecoveryPolicyEvaluator.create(
            dynamodb_resource=dynamodb_resource,
            dynamodb_client=dynamodb_client,
            settings=pol_settings,
            clock=clock,
        )

        health_checker = StandbyHealthChecker(
            settings=resolved_settings,
            lambda_client=lambda_client,
        )
        verifier = CheckoutVerifier(
            settings=resolved_settings,
            state_repo=state_repo,
            health_checker=health_checker,
            http_post=http_post,
        )

        return cls(
            settings=resolved_settings,
            state_repo=state_repo,
            blast_analyzer=blast_analyzer,
            policy_evaluator=policy_evaluator,
            health_checker=health_checker,
            verifier=verifier,
            clock=clock,
        )

    def _now_iso(self) -> str:
        return _format_utc(self._clock())

    def process_event(self, event: NormalisedIncidentEvent) -> OrchestrationOutcome:
        """Execute the recovery workflow for a normalized EventBridge event."""
        classification = str(event.details.get("signal_classification", ""))

        if classification == "MONITORING_SIGNAL":
            logger.info(
                "Ignoring non-failure monitoring signal",
                extra={
                    "structured_fields": {
                        "event_id": event.event_id,
                        "root_service": event.root_service,
                        "alarm_state": event.details.get("alarm_state"),
                    }
                },
            )
            return OrchestrationOutcome(
                status="IGNORED_MONITORING_SIGNAL",
                reason="Non-failure alarm state does not trigger recovery.",
            )

        if classification == "RECOVERY_SIGNAL":
            return self._handle_ok_signal(event)

        if classification != "CONFIRMED_ALARM" and not event.details.get(
            "requires_failover_evaluation", False
        ):
            return OrchestrationOutcome(
                status="IGNORED_MONITORING_SIGNAL",
                reason="Event does not require recovery evaluation.",
            )

        now_iso = self._now_iso()
        incident = self._get_or_create_incident(event, now_iso)
        incident_id = incident["incident_id"]

        if incident["status"] in TERMINAL_INCIDENT_STATUSES:
            return OrchestrationOutcome(
                status="TERMINAL_INCIDENT_SKIPPED",
                incident_id=incident_id,
                reason=f"Incident '{incident_id}' is already terminal ({incident['status']}).",
            )

        lock_expires = _format_utc(
            self._clock() + timedelta(seconds=self._settings.recovery_lock_seconds)
        )
        acquired, routing_config = self._state_repo.acquire_recovery_lock(
            incident_id=incident_id,
            now_iso=now_iso,
            lock_expires_at=lock_expires,
        )
        if routing_config is None:
            self._state_repo.append_audit_log(
                incident_id=incident_id,
                operation="ROUTING_CONFIG_MISSING",
                outcome="FAILED",
                occurred_at=now_iso,
                details={"config_id": self._settings.routing_config_id},
            )
            if incident["status"] == "DETECTED":
                incident = self._state_repo.transition_incident_status(
                    incident_id=incident_id,
                    expected_status="DETECTED",
                    new_status="DIAGNOSING",
                    updated_at=now_iso,
                )
            if incident["status"] == "DIAGNOSING":
                self._state_repo.transition_incident_status(
                    incident_id=incident_id,
                    expected_status="DIAGNOSING",
                    new_status="MANUAL_INTERVENTION_REQUIRED",
                    updated_at=now_iso,
                    summary="Routing configuration record missing; manual intervention required.",
                )
            return OrchestrationOutcome(
                status="MANUAL_INTERVENTION_REQUIRED",
                incident_id=incident_id,
                reason="Shared inventory routing configuration is missing.",
            )

        if not acquired:
            self._state_repo.append_audit_log(
                incident_id=incident_id,
                operation="RECOVERY_LOCK_CONTENTION",
                outcome="SKIPPED",
                occurred_at=now_iso,
                details={
                    "lock_owner": routing_config.get("active_incident_id"),
                    "lock_expires_at": routing_config.get("lock_expires_at"),
                },
            )
            return OrchestrationOutcome(
                status="LOCK_CONTENTION_SKIPPED",
                incident_id=incident_id,
                reason=(
                    f"Another recovery workflow holds the routing lock "
                    f"(owner={routing_config.get('active_incident_id')})."
                ),
            )

        try:
            # Refresh incident under lock to observe any concurrent transitions.
            incident = self._state_repo.get_incident(incident_id) or incident
            current_status = incident["status"]

            if current_status == "VERIFYING":
                return self._resume_verification(incident, routing_config)

            if current_status == "RECOVERING":
                reconciled = self._reconcile_recovering_incident(
                    incident, routing_config
                )
                if reconciled is not None:
                    return reconciled

            if current_status == "DETECTED":
                incident = self._state_repo.transition_incident_status(
                    incident_id=incident_id,
                    expected_status="DETECTED",
                    new_status="DIAGNOSING",
                    updated_at=self._now_iso(),
                )
                self._state_repo.append_audit_log(
                    incident_id=incident_id,
                    operation="INCIDENT_DIAGNOSIS_STARTED",
                    outcome="STARTED",
                    occurred_at=self._now_iso(),
                    details={"root_service": incident["root_service"]},
                )

            return self._diagnose_evaluate_and_execute(
                incident=incident,
                routing_config=routing_config,
            )
        finally:
            self._state_repo.release_recovery_lock(
                incident_id=incident_id,
                now_iso=self._now_iso(),
            )

    def process_operator_action(
        self, op_event: OperatorRecoveryEvent
    ) -> OrchestrationOutcome:
        """Execute a guardrail-reserved manual recovery action requested by an operator."""
        now_iso = self._now_iso()
        incident_id = op_event.incident_id
        incident = self._state_repo.get_incident(incident_id)
        if incident is None:
            return OrchestrationOutcome(
                status="OPERATOR_ACTION_NOT_FOUND",
                incident_id=incident_id,
                action_id=op_event.action_id,
                reason=f"Incident '{incident_id}' was not found.",
            )

        if incident["status"] in TERMINAL_INCIDENT_STATUSES:
            return OrchestrationOutcome(
                status="TERMINAL_INCIDENT_SKIPPED",
                incident_id=incident_id,
                action_id=op_event.action_id,
                reason=f"Incident '{incident_id}' is already terminal ({incident['status']}).",
            )

        raw_action = self._state_repo.actions_table.get_item(
            Key={"action_id": op_event.action_id},
            ConsistentRead=True,
        ).get("Item")
        latest_action = _normalize_dynamo(raw_action) if raw_action else None
        if not latest_action:
            return OrchestrationOutcome(
                status="OPERATOR_ACTION_NOT_FOUND",
                incident_id=incident_id,
                action_id=op_event.action_id,
                reason=f"Recovery action '{op_event.action_id}' was not found.",
            )

        if latest_action.get("status") != "REQUESTED":
            return OrchestrationOutcome(
                status="OPERATOR_ACTION_ALREADY_PROCESSED",
                incident_id=incident_id,
                action_id=op_event.action_id,
                action_type=latest_action.get("action_type"),
                target_service=latest_action.get("target_service"),
                reason=(
                    f"Action '{op_event.action_id}' is already in status "
                    f"'{latest_action.get('status')}'."
                ),
            )

        lock_expires = _format_utc(
            self._clock() + timedelta(seconds=self._settings.recovery_lock_seconds)
        )
        acquired, routing_config = self._state_repo.acquire_recovery_lock(
            incident_id=incident_id,
            now_iso=now_iso,
            lock_expires_at=lock_expires,
        )
        if not acquired or routing_config is None:
            self._state_repo.append_audit_log(
                incident_id=incident_id,
                action_id=op_event.action_id,
                actor=op_event.requested_by,
                operation="OPERATOR_RECOVERY_LOCK_CONTENTION",
                outcome="SKIPPED",
                occurred_at=now_iso,
                details={
                    "lock_owner": routing_config.get("active_incident_id")
                    if routing_config
                    else None
                },
            )
            return OrchestrationOutcome(
                status="LOCK_CONTENTION_SKIPPED",
                incident_id=incident_id,
                action_id=op_event.action_id,
                reason="Another recovery workflow currently holds the routing lock.",
            )

        try:
            pol_mod = self._cp_modules.recovery_policy
            action_model = pol_mod.RecoveryActionRecord.model_validate(latest_action)
            incident = self._state_repo.get_incident(incident_id) or incident
            if incident["status"] == "DETECTED":
                incident = self._state_repo.transition_incident_status(
                    incident_id=incident_id,
                    expected_status="DETECTED",
                    new_status="DIAGNOSING",
                    updated_at=self._now_iso(),
                )
            return self._execute_action(
                incident=incident,
                action=action_model,
                routing_config=routing_config,
            )
        finally:
            self._state_repo.release_recovery_lock(
                incident_id=incident_id,
                now_iso=self._now_iso(),
            )

    def _handle_ok_signal(self, event: NormalisedIncidentEvent) -> OrchestrationOutcome:
        now_iso = self._now_iso()
        active = self._state_repo.find_active_incident(event.root_service)
        if active is None:
            logger.info(
                "Received OK alarm transition with no active incident",
                extra={
                    "structured_fields": {
                        "event_id": event.event_id,
                        "root_service": event.root_service,
                    }
                },
            )
            return OrchestrationOutcome(
                status="OK_SIGNAL_RECORDED",
                reason=f"No active incident for '{event.root_service}' on OK signal.",
            )

        self._state_repo.append_audit_log(
            incident_id=active["incident_id"],
            operation="ALARM_STATE_OK",
            outcome="OBSERVED",
            occurred_at=now_iso,
            details={
                "alarm_name": event.details.get("alarm_name"),
                "previous_state": event.details.get("previous_state"),
                "current_incident_status": active["status"],
            },
        )
        return OrchestrationOutcome(
            status="OK_SIGNAL_RECORDED",
            incident_id=active["incident_id"],
            reason=f"Recorded OK alarm signal for active incident '{active['incident_id']}'.",
        )

    def _get_or_create_incident(
        self,
        event: NormalisedIncidentEvent,
        now_iso: str,
    ) -> dict[str, Any]:
        existing = self._state_repo.find_active_incident(event.root_service)
        if existing is not None:
            self._state_repo.append_audit_log(
                incident_id=existing["incident_id"],
                operation="CORRELATED_ALARM_EVENT",
                outcome="OBSERVED",
                occurred_at=now_iso,
                details={
                    "event_id": event.event_id,
                    "alarm_name": event.details.get("alarm_name"),
                    "failure_type": event.failure_type,
                    "incident_status": existing["status"],
                },
            )
            return existing

        incident_id = f"inc-{uuid4().hex[:10]}"
        alarm_name = event.details.get("alarm_name", "")
        incident = {
            "incident_id": incident_id,
            "root_service": event.root_service,
            "failure_type": event.failure_type,
            "severity": event.severity,
            "status": "DETECTED",
            "blast_radius": [],
            "recovery_action_id": None,
            "retry_count": 0,
            "summary": (
                f"{event.root_service} triggered {event.failure_type}"
                + (f" ({alarm_name})" if alarm_name else "")
            ),
            "detected_at": now_iso,
            "updated_at": now_iso,
            "resolved_at": None,
        }
        created = self._state_repo.create_incident(incident)
        self._state_repo.append_audit_log(
            incident_id=incident_id,
            operation="INCIDENT_DETECTED",
            outcome="SUCCEEDED",
            occurred_at=now_iso,
            details={
                "event_id": event.event_id,
                "root_service": event.root_service,
                "failure_type": event.failure_type,
                "severity": event.severity,
                "alarm_name": alarm_name,
            },
        )
        return created

    def _resume_verification(
        self,
        incident: dict[str, Any],
        routing_config: dict[str, Any],
    ) -> OrchestrationOutcome:
        incident_id = incident["incident_id"]
        action_id = incident.get("recovery_action_id") or "unknown"
        expected_target = routing_config.get("active_inventory", "")
        latest_action = self._state_repo.get_latest_incident_action(incident_id)
        if latest_action and latest_action.get("target_service"):
            expected_target = latest_action["target_service"]
            action_id = latest_action["action_id"]

        return self._verify_and_finalize(
            incident_id=incident_id,
            action_id=action_id,
            action_type=(
                latest_action.get("action_type") if latest_action else "INVENTORY_FAILOVER"
            ),
            expected_target=expected_target,
        )

    def _reconcile_recovering_incident(
        self,
        incident: dict[str, Any],
        routing_config: dict[str, Any],
    ) -> OrchestrationOutcome | None:
        incident_id = incident["incident_id"]
        latest_action = self._state_repo.get_latest_incident_action(incident_id)
        if latest_action is None:
            return None

        action_status = latest_action.get("status")
        action_id = latest_action["action_id"]
        target_service = latest_action["target_service"]
        action_type = latest_action["action_type"]

        # Reconcile an interrupted workflow where failover succeeded before VERIFYING was saved.
        if action_status == "SUCCEEDED" or (
            action_type == "INVENTORY_FAILOVER"
            and routing_config.get("active_inventory") == target_service
        ):
            now_iso = self._now_iso()
            if action_status != "SUCCEEDED":
                self._state_repo.update_action_status(
                    action_id=action_id,
                    expected_status=action_status,
                    new_status="SUCCEEDED",
                    timestamp=now_iso,
                    message=(
                        f"Reconciled completed routing update to '{target_service}' "
                        "after interrupted execution."
                    ),
                )
            self._state_repo.transition_incident_status(
                incident_id=incident_id,
                expected_status="RECOVERING",
                new_status="VERIFYING",
                updated_at=now_iso,
                recovery_action_id=action_id,
            )
            self._state_repo.append_audit_log(
                incident_id=incident_id,
                action_id=action_id,
                operation="WORKFLOW_RECONCILED_TO_VERIFYING",
                outcome="SUCCEEDED",
                occurred_at=now_iso,
                details={"target_service": target_service},
            )
            return self._verify_and_finalize(
                incident_id=incident_id,
                action_id=action_id,
                action_type=action_type,
                expected_target=target_service,
            )

        if action_status == "FAILED":
            now_iso = self._now_iso()
            self._state_repo.transition_incident_status(
                incident_id=incident_id,
                expected_status="RECOVERING",
                new_status="MANUAL_INTERVENTION_REQUIRED",
                updated_at=now_iso,
                summary=latest_action.get("message") or "Previous recovery action failed.",
            )
            return OrchestrationOutcome(
                status="MANUAL_INTERVENTION_REQUIRED",
                incident_id=incident_id,
                action_id=action_id,
                action_type=action_type,
                target_service=target_service,
                reason="Previous recovery action failed; manual intervention required.",
            )

        return OrchestrationOutcome(
            status="RECOVERY_IN_PROGRESS",
            incident_id=incident_id,
            action_id=action_id,
            action_type=action_type,
            target_service=target_service,
            reason=f"Action '{action_id}' is already in status '{action_status}'.",
        )

    def _diagnose_evaluate_and_execute(
        self,
        *,
        incident: dict[str, Any],
        routing_config: dict[str, Any],
    ) -> OrchestrationOutcome:
        dep_mod = self._cp_modules.dependency_graph
        pol_mod = self._cp_modules.recovery_policy
        incident_id = incident["incident_id"]

        routing_model = dep_mod.RoutingConfig.model_validate(routing_config)
        blast_result = self._blast_analyzer.analyze(
            failed_service=incident["root_service"],
            routing_config=routing_model,
        )

        diag_time = self._now_iso()
        self._state_repo.update_incident_blast_radius(
            incident_id=incident_id,
            blast_radius=blast_result.affected_services,
            updated_at=diag_time,
        )
        self._state_repo.append_audit_log(
            incident_id=incident_id,
            operation="BLAST_RADIUS_ANALYZED",
            outcome="SUCCEEDED",
            occurred_at=diag_time,
            details={
                "failed_service": blast_result.failed_service,
                "impact_scope": blast_result.impact_scope,
                "is_active_path": blast_result.is_active_path,
                "is_standby_target": blast_result.is_standby_target,
                "standby_redundancy_lost": blast_result.standby_redundancy_lost,
                "affected_services": blast_result.affected_services,
                "active_inventory": blast_result.active_inventory,
                "standby_inventory": blast_result.standby_inventory,
            },
        )

        incident_ctx = pol_mod.IncidentContext(
            incident_id=incident_id,
            root_service=incident["root_service"],
            failure_type=incident["failure_type"],
            severity=incident["severity"],
            status=incident["status"],
            retry_count=int(incident.get("retry_count", 0)),
            detected_at=incident.get("detected_at"),
        )
        blast_ctx = pol_mod.BlastRadiusContext(
            failed_service=blast_result.failed_service,
            is_known_service=blast_result.is_known_service,
            is_active_path=blast_result.is_active_path,
            is_standby_target=blast_result.is_standby_target,
            standby_redundancy_lost=blast_result.standby_redundancy_lost,
            impact_scope=blast_result.impact_scope,
            active_inventory=blast_result.active_inventory,
            standby_inventory=blast_result.standby_inventory,
            affected_services=blast_result.affected_services,
        )
        routing_snapshot = pol_mod.RoutingStateSnapshot.model_validate(routing_config)

        decision = self._policy_evaluator.evaluate(
            incident=incident_ctx,
            blast_radius=blast_ctx,
            routing_state=routing_snapshot,
        )

        eval_time = self._now_iso()
        if not decision.executable or decision.decision_status != "EXECUTABLE":
            self._state_repo.append_audit_log(
                incident_id=incident_id,
                operation="RECOVERY_POLICY_EVALUATED",
                outcome="SUPPRESSED",
                occurred_at=eval_time,
                details={
                    "decision_id": decision.decision_id,
                    "decision_status": decision.decision_status,
                    "policy_id": decision.policy_id,
                    "suppression_reason": decision.suppression_reason,
                    "reason": decision.reason,
                },
            )
            if decision.suppression_reason in {
                "ACTION_SKIPPED_TERMINAL_INCIDENT",
                "ACTION_SKIPPED_CONCURRENT_RESERVATION",
            }:
                return OrchestrationOutcome(
                    status="SUPPRESSED_NO_OP",
                    incident_id=incident_id,
                    reason=decision.reason,
                )

            if incident["status"] == "DIAGNOSING":
                self._state_repo.transition_incident_status(
                    incident_id=incident_id,
                    expected_status="DIAGNOSING",
                    new_status="MANUAL_INTERVENTION_REQUIRED",
                    updated_at=eval_time,
                    summary=decision.reason,
                )
            return OrchestrationOutcome(
                status="MANUAL_INTERVENTION_REQUIRED",
                incident_id=incident_id,
                action_type=decision.action_type,
                target_service=decision.target_service,
                reason=decision.reason,
            )

        action = decision.recovery_action
        if action is None:
            raise ValueError(
                "EXECUTABLE recovery decision is missing recovery_action payload"
            )

        self._state_repo.append_audit_log(
            incident_id=incident_id,
            action_id=action.action_id,
            operation="RECOVERY_POLICY_EVALUATED",
            outcome="EXECUTABLE",
            occurred_at=eval_time,
            details={
                "decision_id": decision.decision_id,
                "policy_id": decision.policy_id,
                "action_type": action.action_type,
                "target_service": action.target_service,
                "attempt_number": action.attempt_number,
            },
        )

        return self._execute_action(
            incident=incident,
            action=action,
            routing_config=routing_config,
        )

    def _execute_action(
        self,
        *,
        incident: dict[str, Any],
        action: Any,
        routing_config: dict[str, Any],
    ) -> OrchestrationOutcome:
        incident_id = incident["incident_id"]
        action_id = action.action_id
        action_type = action.action_type
        target_service = action.target_service
        start_iso = self._now_iso()

        self._state_repo.update_action_status(
            action_id=action_id,
            expected_status="REQUESTED",
            new_status="RUNNING",
            timestamp=start_iso,
            message=f"Executing {action_type} targeting '{target_service}'.",
        )
        self._state_repo.transition_incident_status(
            incident_id=incident_id,
            expected_status=incident["status"],
            new_status="RECOVERING",
            updated_at=start_iso,
            recovery_action_id=action_id,
            retry_count=action.attempt_number,
        )
        self._state_repo.append_audit_log(
            incident_id=incident_id,
            action_id=action_id,
            operation="RECOVERY_EXECUTION_STARTED",
            outcome="STARTED",
            occurred_at=start_iso,
            details={
                "action_type": action_type,
                "target_service": target_service,
                "attempt_number": action.attempt_number,
                "idempotency_key": action.idempotency_key,
            },
        )

        try:
            if action_type == "INVENTORY_FAILOVER":
                return self._execute_inventory_failover(
                    incident_id=incident_id,
                    action=action,
                    routing_config=routing_config,
                )

            if action_type == "OPEN_CIRCUIT_BREAKER":
                return self._execute_open_circuit_breaker(
                    incident_id=incident_id,
                    action=action,
                )

            msg = (
                f"Automated execution for '{action_type}' is outside MVP failover scope; "
                "escalating for manual intervention."
            )
            fail_iso = self._now_iso()
            self._state_repo.update_action_status(
                action_id=action_id,
                expected_status="RUNNING",
                new_status="FAILED",
                timestamp=fail_iso,
                message=msg,
            )
            self._state_repo.append_audit_log(
                incident_id=incident_id,
                action_id=action_id,
                operation="UNSUPPORTED_ACTION_ESCALATED",
                outcome="FAILED",
                occurred_at=fail_iso,
                details={"action_type": action_type, "target_service": target_service},
            )
            self._state_repo.transition_incident_status(
                incident_id=incident_id,
                expected_status="RECOVERING",
                new_status="MANUAL_INTERVENTION_REQUIRED",
                updated_at=fail_iso,
                summary=msg,
            )
            return OrchestrationOutcome(
                status="MANUAL_INTERVENTION_REQUIRED",
                incident_id=incident_id,
                action_id=action_id,
                action_type=action_type,
                target_service=target_service,
                reason=msg,
            )
        except Exception as exc:
            err_iso = self._now_iso()
            try:
                self._state_repo.update_action_status(
                    action_id=action_id,
                    expected_status="RUNNING",
                    new_status="FAILED",
                    timestamp=err_iso,
                    message=f"Execution failed: {exc}",
                )
                self._state_repo.append_audit_log(
                    incident_id=incident_id,
                    action_id=action_id,
                    operation="RECOVERY_EXECUTION_ERROR",
                    outcome="FAILED",
                    occurred_at=err_iso,
                    details={"error": str(exc)},
                )
            except Exception:
                logger.exception("Failed recording recovery execution error state")
            raise

    def _execute_inventory_failover(
        self,
        *,
        incident_id: str,
        action: Any,
        routing_config: dict[str, Any],
    ) -> OrchestrationOutcome:
        action_id = action.action_id
        active_target = routing_config["active_inventory"]
        standby_target = action.target_service

        if standby_target == active_target or standby_target not in {
            "inventory-a",
            "inventory-b",
        }:
            msg = (
                f"Invalid failover target '{standby_target}' for active_inventory '{active_target}'."
            )
            now_iso = self._now_iso()
            self._state_repo.update_action_status(
                action_id=action_id,
                expected_status="RUNNING",
                new_status="FAILED",
                timestamp=now_iso,
                message=msg,
            )
            self._state_repo.transition_incident_status(
                incident_id=incident_id,
                expected_status="RECOVERING",
                new_status="MANUAL_INTERVENTION_REQUIRED",
                updated_at=now_iso,
                summary=msg,
            )
            return OrchestrationOutcome(
                status="MANUAL_INTERVENTION_REQUIRED",
                incident_id=incident_id,
                action_id=action_id,
                action_type=action.action_type,
                target_service=standby_target,
                reason=msg,
            )

        # 1. Open circuit breaker on the degraded active target first so requests fail fast.
        breaker_now = self._clock()
        breaker_iso = _format_utc(breaker_now)
        breaker_cooldown_iso = _format_utc(
            breaker_now + timedelta(seconds=self._settings.default_cooldown_seconds)
        )
        breaker_reason = (
            f"Opened circuit breaker on '{active_target}' during incident '{incident_id}'"
        )
        self._state_repo.open_circuit_breaker(
            target_service=active_target,
            incident_id=incident_id,
            now_iso=breaker_iso,
            cooldown_until_iso=breaker_cooldown_iso,
            reason=breaker_reason,
        )
        self._state_repo.append_audit_log(
            incident_id=incident_id,
            action_id=action_id,
            operation="OPEN_CIRCUIT_BREAKER",
            outcome="SUCCEEDED",
            occurred_at=breaker_iso,
            details={"target_service": active_target},
        )

        # 2. Verify standby target health before flipping traffic.
        health = self._health_checker.check(standby_target)
        if not health.healthy:
            fail_iso = self._now_iso()
            msg = (
                f"Standby target '{standby_target}' failed pre-failover health check: "
                f"{health.reason}. Routing left isolated without switching to unhealthy standby."
            )
            self._state_repo.update_action_status(
                action_id=action_id,
                expected_status="RUNNING",
                new_status="FAILED",
                timestamp=fail_iso,
                message=msg,
            )
            self._state_repo.append_audit_log(
                incident_id=incident_id,
                action_id=action_id,
                operation="STANDBY_HEALTH_CHECK",
                outcome="FAILED",
                occurred_at=fail_iso,
                details={
                    "target_service": standby_target,
                    "status_code": health.status_code,
                    "duration_ms": health.duration_ms,
                    "reason": health.reason,
                },
            )
            self._state_repo.transition_incident_status(
                incident_id=incident_id,
                expected_status="RECOVERING",
                new_status="MANUAL_INTERVENTION_REQUIRED",
                updated_at=fail_iso,
                summary=msg,
            )
            return OrchestrationOutcome(
                status="MANUAL_INTERVENTION_REQUIRED",
                incident_id=incident_id,
                action_id=action_id,
                action_type=action.action_type,
                target_service=standby_target,
                reason=msg,
            )

        self._state_repo.append_audit_log(
            incident_id=incident_id,
            action_id=action_id,
            operation="STANDBY_HEALTH_CHECK",
            outcome="SUCCEEDED",
            occurred_at=self._now_iso(),
            details={
                "target_service": standby_target,
                "status_code": health.status_code,
                "duration_ms": health.duration_ms,
            },
        )

        # 3. Conditionally flip active_inventory to healthy standby target.
        flip_now = self._clock()
        flip_iso = _format_utc(flip_now)
        flip_cooldown_iso = _format_utc(
            flip_now + timedelta(seconds=self._settings.default_cooldown_seconds)
        )
        flip_reason = (
            f"Opened {active_target} breaker and failed over active route to healthy {standby_target}"
        )
        updated_routing = self._state_repo.execute_inventory_failover(
            expected_active=active_target,
            new_active=standby_target,
            incident_id=incident_id,
            now_iso=flip_iso,
            cooldown_until_iso=flip_cooldown_iso,
            reason=flip_reason,
        )

        self._state_repo.append_audit_log(
            incident_id=incident_id,
            action_id=action_id,
            operation="UPDATE_INVENTORY_ROUTING",
            outcome="SUCCEEDED",
            occurred_at=flip_iso,
            details={
                "previous_active_inventory": active_target,
                "new_active_inventory": standby_target,
                "routing_version": updated_routing.get("version"),
            },
        )
        self._state_repo.update_action_status(
            action_id=action_id,
            expected_status="RUNNING",
            new_status="SUCCEEDED",
            timestamp=flip_iso,
            message=flip_reason,
        )
        self._state_repo.transition_incident_status(
            incident_id=incident_id,
            expected_status="RECOVERING",
            new_status="VERIFYING",
            updated_at=flip_iso,
            recovery_action_id=action_id,
        )

        return self._verify_and_finalize(
            incident_id=incident_id,
            action_id=action_id,
            action_type=action.action_type,
            expected_target=standby_target,
        )

    def _execute_open_circuit_breaker(
        self,
        *,
        incident_id: str,
        action: Any,
    ) -> OrchestrationOutcome:
        now = self._clock()
        now_iso = _format_utc(now)
        cooldown_iso = _format_utc(
            now + timedelta(seconds=self._settings.default_cooldown_seconds)
        )
        target_service = action.target_service
        reason = f"Opened circuit breaker on '{target_service}' for incident '{incident_id}'"
        self._state_repo.open_circuit_breaker(
            target_service=target_service,
            incident_id=incident_id,
            now_iso=now_iso,
            cooldown_until_iso=cooldown_iso,
            reason=reason,
        )
        self._state_repo.append_audit_log(
            incident_id=incident_id,
            action_id=action.action_id,
            operation="OPEN_CIRCUIT_BREAKER",
            outcome="SUCCEEDED",
            occurred_at=now_iso,
            details={"target_service": target_service},
        )
        self._state_repo.update_action_status(
            action_id=action.action_id,
            expected_status="RUNNING",
            new_status="SUCCEEDED",
            timestamp=now_iso,
            message=reason,
        )
        self._state_repo.transition_incident_status(
            incident_id=incident_id,
            expected_status="RECOVERING",
            new_status="MANUAL_INTERVENTION_REQUIRED",
            updated_at=now_iso,
            summary=f"{reason}; awaiting operator confirmation to restore traffic.",
        )
        return OrchestrationOutcome(
            status="MANUAL_INTERVENTION_REQUIRED",
            incident_id=incident_id,
            action_id=action.action_id,
            action_type=action.action_type,
            target_service=target_service,
            reason=reason,
        )

    def _verify_and_finalize(
        self,
        *,
        incident_id: str,
        action_id: str,
        action_type: str,
        expected_target: str,
    ) -> OrchestrationOutcome:
        verification: VerificationOutcome = self._verifier.verify(
            incident_id=incident_id,
            action_id=action_id,
            expected_target=expected_target,
        )
        verify_iso = self._now_iso()

        if verification.passed:
            self._state_repo.append_audit_log(
                incident_id=incident_id,
                action_id=action_id,
                operation="POST_RECOVERY_VERIFICATION",
                outcome="SUCCEEDED",
                occurred_at=verify_iso,
                details={
                    "verified_target": verification.target_service,
                    "http_status": verification.http_status,
                    "order_id": verification.order_id,
                    "reservation_id": verification.reservation_id,
                    "duration_ms": verification.duration_ms,
                    "attempts": verification.attempts,
                },
            )
            self._state_repo.transition_incident_status(
                incident_id=incident_id,
                expected_status="VERIFYING",
                new_status="RECOVERED",
                updated_at=verify_iso,
                resolved_at=verify_iso,
                summary=verification.reason,
            )
            return OrchestrationOutcome(
                status="RECOVERED",
                incident_id=incident_id,
                action_id=action_id,
                action_type=action_type,
                target_service=expected_target,
                verification_passed=True,
                reason=verification.reason,
            )

        self._state_repo.append_audit_log(
            incident_id=incident_id,
            action_id=action_id,
            operation="POST_RECOVERY_VERIFICATION",
            outcome="FAILED",
            occurred_at=verify_iso,
            details={
                "expected_target": verification.target_service,
                "http_status": verification.http_status,
                "duration_ms": verification.duration_ms,
                "attempts": verification.attempts,
                "reason": verification.reason,
            },
        )
        # Do not switch routing back and forth on failed verification; escalate safely.
        self._state_repo.transition_incident_status(
            incident_id=incident_id,
            expected_status="VERIFYING",
            new_status="MANUAL_INTERVENTION_REQUIRED",
            updated_at=verify_iso,
            summary=verification.reason,
        )
        return OrchestrationOutcome(
            status="MANUAL_INTERVENTION_REQUIRED",
            incident_id=incident_id,
            action_id=action_id,
            action_type=action_type,
            target_service=expected_target,
            verification_passed=False,
            reason=verification.reason,
        )
