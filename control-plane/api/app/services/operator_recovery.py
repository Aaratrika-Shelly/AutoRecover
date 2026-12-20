"""Guardrailed operator recovery service for POST /api/v1/recovery/actions."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.config import Settings
from app.exceptions import (
    BadRequestError,
    IdempotencyConflictError,
    NotFoundError,
    RepositoryError,
    StateConflictError,
)
from app.models.actions import ManualRecoveryActionRequest, ManualRecoveryActionResponse
from app.models.incidents import IncidentRecord
from app.module_loader import load_control_plane_modules
from app.repositories.base import (
    IncidentRepository,
    RecoveryActionRepository,
    RoutingConfigRepository,
)

_LOGGER = logging.getLogger("autorecover.control_plane_api")

_TERMINAL_INCIDENT_STATUSES = frozenset(
    {"RECOVERED", "RECOVERY_FAILED", "MANUAL_INTERVENTION_REQUIRED"}
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class OperatorRecoveryService:
    """Evaluates policy guardrails and dispatches manual recovery actions to Recovery Worker."""

    def __init__(
        self,
        *,
        settings: Settings,
        incident_repository: IncidentRepository,
        action_repository: RecoveryActionRepository,
        routing_repository: RoutingConfigRepository,
        dynamodb_resource: Any | None = None,
        dynamodb_client: Any | None = None,
        lambda_client: Any | None = None,
    ) -> None:
        self._settings = settings
        self._incident_repo = incident_repository
        self._action_repo = action_repository
        self._routing_repo = routing_repository
        self._dynamodb_resource = dynamodb_resource
        self._dynamodb_client = dynamodb_client
        self._lambda_client = lambda_client or boto3.client(
            "lambda",
            region_name=settings.aws_region,
        )
        self._cp_modules = load_control_plane_modules()

    def _check_standby_eligibility(self, target_service: str) -> Any:
        pol_mod = self._cp_modules.recovery_policy
        function_map = {
            "inventory-a": self._settings.inventory_a_function,
            "inventory-b": self._settings.inventory_b_function,
        }
        fn_name = function_map.get(target_service)
        if not fn_name:
            return pol_mod.StandbyEligibility(
                target_service=target_service,
                eligible=False,
                reason=f"Unsupported standby target '{target_service}'",
            )
        try:
            response = self._lambda_client.invoke(
                FunctionName=fn_name,
                InvocationType="RequestResponse",
                Payload=json.dumps({"operation": "health_check"}).encode("utf-8"),
            )
            if response.get("FunctionError"):
                return pol_mod.StandbyEligibility(
                    target_service=target_service,
                    eligible=False,
                    reason=f"Health check returned FunctionError: {response.get('FunctionError')}",
                )
            raw_payload = response.get("Payload")
            if raw_payload is None:
                return pol_mod.StandbyEligibility(
                    target_service=target_service,
                    eligible=False,
                    reason="Standby health check returned empty payload",
                )
            raw_bytes = raw_payload.read()
            if isinstance(raw_bytes, bytes):
                raw_bytes = raw_bytes.decode("utf-8")
            parsed = json.loads(raw_bytes)
            body = parsed.get("body") if isinstance(parsed, dict) else None
            healthy = (
                isinstance(parsed, dict)
                and parsed.get("status_code") == 200
                and isinstance(body, dict)
                and body.get("status") == "healthy"
                and body.get("service") == target_service
            )
            if not healthy:
                return pol_mod.StandbyEligibility(
                    target_service=target_service,
                    eligible=False,
                    reason=f"Standby target '{target_service}' failed health check",
                )
            return pol_mod.StandbyEligibility(
                target_service=target_service,
                eligible=True,
                reason="Standby target reported healthy",
            )
        except Exception as exc:
            return pol_mod.StandbyEligibility(
                target_service=target_service,
                eligible=False,
                reason=f"Standby health check invocation failed: {exc}",
            )

    def _build_blast_context(self, incident: IncidentRecord, routing: Any) -> Any:
        dep_mod = self._cp_modules.dependency_graph
        pol_mod = self._cp_modules.recovery_policy
        _, base_graph = dep_mod.initialize_dependency_graph()
        analyzer = dep_mod.BlastRadiusAnalyzer(base_graph=base_graph)
        dep_routing = dep_mod.RoutingConfig(
            config_id=routing.config_id,
            active_inventory=routing.active_inventory,
            standby_inventory=routing.standby_inventory,
            targets={
                k: dep_mod.TargetCircuitBreakerState(**v.model_dump())
                for k, v in routing.targets.items()
            },
            cooldown_until=routing.cooldown_until,
            version=routing.version,
        )
        blast = analyzer.analyze(
            failed_service=incident.root_service,
            routing_config=dep_routing,
        )
        return pol_mod.BlastRadiusContext(
            failed_service=blast.failed_service,
            is_known_service=blast.is_known_service,
            is_active_path=blast.is_active_path,
            is_standby_target=blast.is_standby_target,
            standby_redundancy_lost=blast.standby_redundancy_lost,
            impact_scope=blast.impact_scope,
            active_inventory=blast.active_inventory,
            standby_inventory=blast.standby_inventory,
            affected_services=blast.affected_services,
        )

    def request_manual_recovery(
        self, req: ManualRecoveryActionRequest
    ) -> ManualRecoveryActionResponse:
        # 1. Idempotency check on incident + operator idempotency_key
        existing_action = self._action_repo.find_action_by_operator_key(
            incident_id=req.incident_id,
            operator_idempotency_key=req.idempotency_key,
        )
        if existing_action is not None:
            if (
                existing_action.action_type != req.action_type
                or existing_action.target_service != req.target_service
            ):
                raise IdempotencyConflictError(
                    "Idempotency key was reused with different action parameters",
                    details={
                        "incident_id": req.incident_id,
                        "action_id": existing_action.action_id,
                    },
                )
            return ManualRecoveryActionResponse(
                action_id=existing_action.action_id,
                incident_id=existing_action.incident_id,
                status=existing_action.status,
                message="Recovery action already recorded for idempotency_key",
            )

        # 2. Verify incident exists and is not terminal
        incident = self._incident_repo.get_incident(req.incident_id)
        if incident is None:
            raise NotFoundError(
                f"Incident not found: {req.incident_id}",
                details={"incident_id": req.incident_id},
            )
        if incident.status in _TERMINAL_INCIDENT_STATUSES:
            raise StateConflictError(
                f"Incident '{req.incident_id}' is already in terminal state '{incident.status}'",
                details={"incident_id": req.incident_id, "status": incident.status},
            )

        routing = self._routing_repo.get_routing_config()
        if routing is None:
            raise StateConflictError(
                "Inventory routing configuration is missing",
                details={"config_id": self._settings.routing_config_id},
            )

        # 3. Validate target before reserving any policy guardrail slot
        if req.action_type == "INVENTORY_FAILOVER":
            if req.target_service not in {"inventory-a", "inventory-b"}:
                raise BadRequestError(
                    f"Unsupported failover target '{req.target_service}'",
                    details={"parameter": "target_service"},
                )
            if req.target_service != routing.standby_inventory:
                raise StateConflictError(
                    f"Target '{req.target_service}' is not the current standby inventory ('{routing.standby_inventory}')",
                    details={
                        "active_inventory": routing.active_inventory,
                        "standby_inventory": routing.standby_inventory,
                    },
                )

        # 4. Evaluate through RecoveryPolicyEvaluator (enforces cooldown, retries, standby eligibility)
        pol_mod = self._cp_modules.recovery_policy
        pol_settings = pol_mod.PolicyEngineSettings(
            policies_table=self._settings.policies_table,
            incidents_table=self._settings.incidents_table,
            actions_table=self._settings.recovery_actions_table,
            guardrails_table=self._settings.guardrails_table,
            routing_table=self._settings.routing_table,
            routing_config_id=self._settings.routing_config_id,
            default_cooldown_seconds=self._settings.default_cooldown_seconds,
            default_max_retries=self._settings.default_max_retries,
            aws_region=self._settings.aws_region,
            log_level=self._settings.log_level,
        )
        evaluator = pol_mod.RecoveryPolicyEvaluator.create(
            dynamodb_resource=self._dynamodb_resource,
            dynamodb_client=self._dynamodb_client,
            settings=pol_settings,
        )
        standby_eligibility = (
            self._check_standby_eligibility(req.target_service)
            if req.action_type == "INVENTORY_FAILOVER"
            else None
        )
        blast_ctx = self._build_blast_context(incident, routing)
        incident_ctx = pol_mod.IncidentContext(
            incident_id=incident.incident_id,
            root_service=incident.root_service,
            failure_type=incident.failure_type,
            severity=incident.severity,
            status=incident.status,
            retry_count=incident.retry_count,
            detected_at=incident.detected_at,
        )
        routing_snapshot = pol_mod.RoutingStateSnapshot.model_validate(
            routing.model_dump()
        )
        matching_policy = next(
            (
                policy
                for policy in evaluator.repository.list_policies()
                if policy.matches(incident_ctx, blast_ctx, routing_snapshot)
            ),
            None,
        )
        if matching_policy is not None and matching_policy.action_type != req.action_type:
            raise StateConflictError(
                (
                    f"Requested action_type '{req.action_type}' does not match applicable "
                    f"policy '{matching_policy.policy_id}' ({matching_policy.action_type})"
                ),
                details={"policy_id": matching_policy.policy_id},
            )

        decision = evaluator.evaluate(
            incident=incident_ctx,
            blast_radius=blast_ctx,
            routing_state=routing_snapshot,
            standby_eligibility=standby_eligibility,
        )

        if not decision.executable or decision.decision_status != "EXECUTABLE":
            raise StateConflictError(
                decision.reason,
                details={
                    "decision_id": decision.decision_id,
                    "suppression_reason": decision.suppression_reason,
                },
            )

        action = decision.recovery_action
        if action is None:
            raise RepositoryError("Policy evaluation returned no action record", status_code=500)

        if action.action_type != req.action_type or action.target_service != req.target_service:
            raise StateConflictError(
                (
                    f"Requested action ({req.action_type} -> {req.target_service}) "
                    f"conflicts with policy selection ({action.action_type} -> {action.target_service})"
                ),
                details={"decision_id": decision.decision_id},
            )

        # 5. Record operator idempotency key + append audit record
        self._action_repo.attach_operator_idempotency_key(
            action_id=action.action_id,
            operator_idempotency_key=req.idempotency_key,
        )
        now_iso = _utc_now_iso()
        self._incident_repo.append_audit_log(
            incident_id=req.incident_id,
            action_id=action.action_id,
            actor="operator",
            operation="OPERATOR_RECOVERY_REQUESTED",
            outcome="REQUESTED",
            occurred_at=now_iso,
            details={
                "action_type": req.action_type,
                "target_service": req.target_service,
                "idempotency_key": req.idempotency_key,
                "decision_id": decision.decision_id,
            },
        )

        # 6. Dispatch asynchronously to Recovery Worker Lambda
        worker_payload = {
            "source": "autorecover.control_plane_api",
            "detail-type": "Operator Recovery Action Requested",
            "action_id": action.action_id,
            "incident_id": req.incident_id,
            "action_type": req.action_type,
            "target_service": req.target_service,
            "idempotency_key": req.idempotency_key,
            "requested_by": "operator",
        }
        try:
            self._lambda_client.invoke(
                FunctionName=self._settings.recovery_worker_function,
                InvocationType="Event",
                Payload=json.dumps(worker_payload).encode("utf-8"),
            )
        except (ClientError, BotoCoreError) as exc:
            _LOGGER.exception("Failed dispatching operator action to Recovery Worker")
            raise RepositoryError(
                "Unable to dispatch recovery action to Recovery Worker",
                status_code=503,
            ) from exc

        return ManualRecoveryActionResponse(
            action_id=action.action_id,
            incident_id=req.incident_id,
            status="REQUESTED",
            message="Recovery action accepted for execution",
        )
