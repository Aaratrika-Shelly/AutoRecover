"""Deterministic recovery policy evaluation and guardrail enforcement."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any, Callable
from uuid import uuid4

from app.config import PolicyEngineSettings
from app.exceptions import GuardrailReservationConflictError
from app.models import (
    TERMINAL_INCIDENT_STATUSES,
    BlastRadiusContext,
    IncidentContext,
    RecoveryActionRecord,
    RecoveryDecision,
    RecoveryPolicy,
    RoutingStateSnapshot,
    StandbyEligibility,
    SuppressionReason,
)
from app.repository import GuardrailState, PolicyHistoryRepository

logger = logging.getLogger("autorecover.recovery_policy")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(timestamp: str | None) -> datetime | None:
    if not timestamp:
        return None
    normalized = timestamp.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _log_event(level: int, event: str, **fields: Any) -> None:
    payload = {"component": "recovery_policy", "event": event, **fields}
    logger.log(level, json.dumps(payload, default=str))


class RecoveryPolicyEvaluator:
    """Evaluates incidents and blast radius against deterministic policies and guardrails."""

    def __init__(
        self,
        repository: PolicyHistoryRepository,
        settings: PolicyEngineSettings | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.settings = settings or repository.settings
        self.clock = clock or _utc_now

    @classmethod
    def create(
        cls,
        *,
        dynamodb_resource: Any | None = None,
        dynamodb_client: Any | None = None,
        settings: PolicyEngineSettings | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> "RecoveryPolicyEvaluator":
        """Build an evaluator backed by DynamoDB history and guardrail tables."""
        resolved_settings = settings or PolicyEngineSettings.from_env()
        repo = PolicyHistoryRepository(
            dynamodb_resource=dynamodb_resource,
            dynamodb_client=dynamodb_client,
            settings=resolved_settings,
        )
        return cls(repository=repo, settings=resolved_settings, clock=clock)

    def _build_suppressed_decision(
        self,
        *,
        decision_id: str,
        incident: IncidentContext,
        policy: RecoveryPolicy | None,
        suppression_reason: SuppressionReason,
        reason: str,
        now_iso: str,
        target_service: str | None = None,
        record_history: bool = True,
    ) -> RecoveryDecision:
        resolved_target = target_service or incident.root_service
        if record_history and policy is not None:
            rejected_record = RecoveryActionRecord(
                action_id=f"sup-{decision_id}",
                incident_id=incident.incident_id,
                policy_id=policy.policy_id,
                action_type=policy.action_type,
                target_service=resolved_target,
                status="REJECTED",
                attempt_number=0,
                idempotency_key=f"{incident.incident_id}:SUPPRESSED:{decision_id}",
                requested_at=now_iso,
                completed_at=now_iso,
                message=reason,
                suppression_reason=suppression_reason,
            )
            self.repository.record_suppressed_action(rejected_record)

        _log_event(
            logging.INFO,
            "recovery_decision_suppressed",
            decision_id=decision_id,
            incident_id=incident.incident_id,
            policy_id=policy.policy_id if policy else None,
            suppression_reason=suppression_reason,
            target_service=resolved_target,
        )
        return RecoveryDecision(
            decision_id=decision_id,
            incident_id=incident.incident_id,
            policy_id=policy.policy_id if policy else None,
            decision_status="SUPPRESSED",
            executable=False,
            suppression_reason=suppression_reason,
            action_type=policy.action_type if policy else None,
            target_service=resolved_target if policy else None,
            reason=reason,
            evaluated_at=now_iso,
            policy_snapshot=policy.model_dump() if policy else {},
        )

    def _resolve_target_and_eligibility(
        self,
        *,
        policy: RecoveryPolicy,
        incident: IncidentContext,
        routing_state: RoutingStateSnapshot | None,
        standby_eligibility: StandbyEligibility | None,
    ) -> tuple[str | None, SuppressionReason | None, str | None]:
        if policy.action_type == "INVENTORY_FAILOVER":
            if routing_state is None:
                return (
                    None,
                    "ACTION_SKIPPED_STANDBY_UNAVAILABLE",
                    "Cannot evaluate inventory failover without routing configuration.",
                )
            candidate_target = routing_state.standby_inventory
            if candidate_target == incident.root_service:
                return (
                    candidate_target,
                    "ACTION_SKIPPED_INELIGIBLE_TARGET",
                    f"Target '{candidate_target}' matches the failed service and cannot be failed over onto itself.",
                )
            if (
                standby_eligibility is not None
                and standby_eligibility.target_service == candidate_target
                and not standby_eligibility.eligible
            ):
                detail = standby_eligibility.reason or "Standby target failed eligibility check"
                return (
                    candidate_target,
                    "ACTION_SKIPPED_STANDBY_UNAVAILABLE",
                    f"Standby target '{candidate_target}' is unavailable/ineligible: {detail}.",
                )
            target_cb = routing_state.targets.get(candidate_target)
            if target_cb is not None and target_cb.circuit_breaker_state == "OPEN":
                return (
                    candidate_target,
                    "ACTION_SKIPPED_STANDBY_UNAVAILABLE",
                    f"Standby target '{candidate_target}' circuit breaker is OPEN and ineligible for failover.",
                )
            return candidate_target, None, None

        if policy.action_type == "OPEN_CIRCUIT_BREAKER":
            if (
                incident.root_service == "inventory-router"
                and routing_state is not None
            ):
                return routing_state.active_inventory, None, None
            return incident.root_service, None, None

        return incident.root_service, None, None

    def _is_cooldown_active(
        self,
        *,
        now: datetime,
        service_guardrail: GuardrailState | None,
        routing_state: RoutingStateSnapshot | None,
        policy: RecoveryPolicy,
    ) -> str | None:
        if service_guardrail and service_guardrail.cooldown_until:
            cooldown_dt = _parse_utc(service_guardrail.cooldown_until)
            if cooldown_dt is not None and now < cooldown_dt:
                return (
                    f"Action '{policy.action_type}' for '{service_guardrail.guardrail_key}' "
                    f"is within cooldown window until {service_guardrail.cooldown_until}."
                )
        if (
            policy.action_type == "INVENTORY_FAILOVER"
            and routing_state is not None
            and routing_state.cooldown_until
        ):
            routing_cooldown = _parse_utc(routing_state.cooldown_until)
            if routing_cooldown is not None and now < routing_cooldown:
                return (
                    f"Global routing failover cooldown is active until {routing_state.cooldown_until}."
                )
        return None

    def _classify_conflict(
        self,
        *,
        service_key: str,
        incident_key: str,
        now: datetime,
        policy: RecoveryPolicy,
    ) -> tuple[SuppressionReason, str]:
        latest_service = self.repository.get_guardrail_state(service_key)
        latest_incident = self.repository.get_guardrail_state(incident_key)

        if latest_incident and latest_incident.executed_attempts >= policy.max_retries:
            return (
                "ACTION_SKIPPED_RETRY_LIMIT",
                f"Concurrent check confirmed retry limit ({policy.max_retries}) reached for incident.",
            )
        if latest_service and latest_service.cooldown_until:
            cooldown_dt = _parse_utc(latest_service.cooldown_until)
            if cooldown_dt is not None and now < cooldown_dt:
                return (
                    "ACTION_SKIPPED_COOLDOWN",
                    f"Concurrent event lost cooldown race; active cooldown until {latest_service.cooldown_until}.",
                )
        return (
            "ACTION_SKIPPED_CONCURRENT_RESERVATION",
            "Concurrent worker reserved recovery execution slot first.",
        )

    def evaluate(
        self,
        *,
        incident: IncidentContext | dict[str, Any],
        blast_radius: BlastRadiusContext | dict[str, Any],
        routing_state: RoutingStateSnapshot | dict[str, Any] | None = None,
        standby_eligibility: StandbyEligibility | dict[str, Any] | None = None,
    ) -> RecoveryDecision:
        """Evaluate an incident and return an EXECUTABLE, SUPPRESSED, or NO_MATCH decision."""
        incident_ctx = (
            incident
            if isinstance(incident, IncidentContext)
            else IncidentContext.model_validate(incident)
        )
        blast_ctx = (
            blast_radius
            if isinstance(blast_radius, BlastRadiusContext)
            else BlastRadiusContext.model_validate(blast_radius)
        )
        resolved_routing = (
            routing_state
            if isinstance(routing_state, RoutingStateSnapshot) or routing_state is None
            else RoutingStateSnapshot.model_validate(routing_state)
        )
        if resolved_routing is None:
            resolved_routing = self.repository.get_routing_state()

        resolved_eligibility = (
            standby_eligibility
            if isinstance(standby_eligibility, StandbyEligibility)
            or standby_eligibility is None
            else StandbyEligibility.model_validate(standby_eligibility)
        )

        now = self.clock()
        now_iso = _format_utc(now)
        decision_id = f"dec-{uuid4().hex[:10]}"

        persisted_incident = self.repository.get_incident_record(incident_ctx.incident_id)
        effective_status = (
            persisted_incident.get("status", incident_ctx.status)
            if persisted_incident
            else incident_ctx.status
        )
        if effective_status in TERMINAL_INCIDENT_STATUSES:
            return self._build_suppressed_decision(
                decision_id=decision_id,
                incident=incident_ctx,
                policy=None,
                suppression_reason="ACTION_SKIPPED_TERMINAL_INCIDENT",
                reason=f"Incident '{incident_ctx.incident_id}' is already in terminal state '{effective_status}'.",
                now_iso=now_iso,
                record_history=False,
            )

        if blast_ctx.is_standby_target or blast_ctx.impact_scope == "STANDBY_CAPACITY":
            return self._build_suppressed_decision(
                decision_id=decision_id,
                incident=incident_ctx,
                policy=None,
                suppression_reason="ACTION_SKIPPED_STANDBY_FAILURE",
                reason=(
                    f"Failure on '{incident_ctx.root_service}' affects standby capacity "
                    "(redundancy loss) rather than the active request path; automated failover skipped."
                ),
                now_iso=now_iso,
                record_history=False,
            )

        policies = self.repository.list_policies()
        matching_policy = next(
            (
                policy
                for policy in policies
                if policy.matches(incident_ctx, blast_ctx, resolved_routing)
            ),
            None,
        )
        if matching_policy is None:
            _log_event(
                logging.INFO,
                "recovery_policy_no_match",
                decision_id=decision_id,
                incident_id=incident_ctx.incident_id,
                root_service=incident_ctx.root_service,
                failure_type=incident_ctx.failure_type,
                severity=incident_ctx.severity,
            )
            return RecoveryDecision(
                decision_id=decision_id,
                incident_id=incident_ctx.incident_id,
                policy_id=None,
                decision_status="NO_MATCH",
                executable=False,
                suppression_reason="NO_APPLICABLE_POLICY",
                reason=(
                    f"No enabled recovery policy matched service '{incident_ctx.root_service}' "
                    f"with failure_type='{incident_ctx.failure_type}' and severity='{incident_ctx.severity}'."
                ),
                evaluated_at=now_iso,
            )

        target_service, eligibility_error, eligibility_msg = (
            self._resolve_target_and_eligibility(
                policy=matching_policy,
                incident=incident_ctx,
                routing_state=resolved_routing,
                standby_eligibility=resolved_eligibility,
            )
        )
        if eligibility_error is not None:
            return self._build_suppressed_decision(
                decision_id=decision_id,
                incident=incident_ctx,
                policy=matching_policy,
                suppression_reason=eligibility_error,
                reason=eligibility_msg or "Target service is ineligible for recovery action.",
                now_iso=now_iso,
                target_service=target_service,
            )

        assert target_service is not None

        service_key = f"service:{incident_ctx.root_service}:{matching_policy.action_type}"
        incident_key = f"incident:{incident_ctx.incident_id}:{matching_policy.action_type}"

        service_guardrail = self.repository.get_guardrail_state(service_key)
        incident_guardrail = self.repository.get_guardrail_state(incident_key)
        historical_attempts = self.repository.count_executed_attempts(
            incident_ctx.incident_id,
            matching_policy.action_type,
        )

        # Authoritative attempt count reconciles persisted action history and guardrail counter.
        executed_attempts = max(
            historical_attempts,
            incident_guardrail.executed_attempts if incident_guardrail else 0,
        )

        if executed_attempts >= matching_policy.max_retries:
            return self._build_suppressed_decision(
                decision_id=decision_id,
                incident=incident_ctx,
                policy=matching_policy,
                suppression_reason="ACTION_SKIPPED_RETRY_LIMIT",
                reason=(
                    f"Retry limit reached ({executed_attempts}/{matching_policy.max_retries}) "
                    f"for incident '{incident_ctx.incident_id}' and action '{matching_policy.action_type}'."
                ),
                now_iso=now_iso,
                target_service=target_service,
            )

        cooldown_reason = self._is_cooldown_active(
            now=now,
            service_guardrail=service_guardrail,
            routing_state=resolved_routing,
            policy=matching_policy,
        )
        if cooldown_reason is not None:
            return self._build_suppressed_decision(
                decision_id=decision_id,
                incident=incident_ctx,
                policy=matching_policy,
                suppression_reason="ACTION_SKIPPED_COOLDOWN",
                reason=cooldown_reason,
                now_iso=now_iso,
                target_service=target_service,
            )

        next_attempt = executed_attempts + 1
        action_id = f"act-{uuid4().hex[:10]}"
        idempotency_key = (
            f"{incident_ctx.incident_id}:{matching_policy.action_type}:attempt-{next_attempt}"
        )
        cooldown_until_iso = _format_utc(
            now + timedelta(seconds=matching_policy.cooldown_seconds)
        )
        selection_reason = (
            f"Matched policy '{matching_policy.policy_id}' for '{incident_ctx.root_service}' "
            f"({incident_ctx.failure_type}, {incident_ctx.severity}); "
            f"authorized '{matching_policy.action_type}' targeting '{target_service}' "
            f"(attempt {next_attempt}/{matching_policy.max_retries})."
        )
        action_record = RecoveryActionRecord(
            action_id=action_id,
            incident_id=incident_ctx.incident_id,
            policy_id=matching_policy.policy_id,
            action_type=matching_policy.action_type,
            target_service=target_service,
            status="REQUESTED",
            attempt_number=next_attempt,
            idempotency_key=idempotency_key,
            requested_at=now_iso,
            message=selection_reason,
        )

        try:
            self.repository.reserve_execution_slot(
                service_key=service_key,
                incident_key=incident_key,
                service_guardrail=service_guardrail,
                incident_guardrail=incident_guardrail,
                now_iso=now_iso,
                cooldown_until_iso=cooldown_until_iso,
                max_retries=matching_policy.max_retries,
                initial_incident_attempts=historical_attempts,
                action_record=action_record,
            )
        except GuardrailReservationConflictError:
            suppression_reason, conflict_reason = self._classify_conflict(
                service_key=service_key,
                incident_key=incident_key,
                now=now,
                policy=matching_policy,
            )
            return self._build_suppressed_decision(
                decision_id=decision_id,
                incident=incident_ctx,
                policy=matching_policy,
                suppression_reason=suppression_reason,
                reason=conflict_reason,
                now_iso=now_iso,
                target_service=target_service,
            )

        _log_event(
            logging.INFO,
            "recovery_decision_authorized",
            decision_id=decision_id,
            incident_id=incident_ctx.incident_id,
            policy_id=matching_policy.policy_id,
            action_id=action_id,
            action_type=matching_policy.action_type,
            target_service=target_service,
            attempt_number=next_attempt,
        )
        return RecoveryDecision(
            decision_id=decision_id,
            incident_id=incident_ctx.incident_id,
            policy_id=matching_policy.policy_id,
            decision_status="EXECUTABLE",
            executable=True,
            action_type=matching_policy.action_type,
            target_service=target_service,
            attempt_number=next_attempt,
            idempotency_key=idempotency_key,
            reason=selection_reason,
            evaluated_at=now_iso,
            policy_snapshot=matching_policy.model_dump(),
            recovery_action=action_record,
        )
