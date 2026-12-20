"""Pydantic contracts for incident context, recovery policies, actions, and decisions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

FailureType = Literal[
    "HIGH_LATENCY",
    "UNAVAILABLE",
    "HIGH_ERROR_RATE",
    "THROTTLING",
    "QUEUE_BACKLOG",
    "UNKNOWN",
]
Severity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
IncidentStatus = Literal[
    "DETECTED",
    "DIAGNOSING",
    "RECOVERING",
    "VERIFYING",
    "RECOVERED",
    "RECOVERY_FAILED",
    "MANUAL_INTERVENTION_REQUIRED",
]
ActionType = Literal[
    "INVENTORY_FAILOVER",
    "OPEN_CIRCUIT_BREAKER",
    "QUEUE_BACKLOG_MITIGATION",
    "TRAFFIC_THROTTLING",
]
ActionStatus = Literal["REQUESTED", "RUNNING", "SUCCEEDED", "FAILED", "REJECTED"]
CircuitBreakerState = Literal["CLOSED", "OPEN", "HALF_OPEN"]
DecisionStatus = Literal["EXECUTABLE", "SUPPRESSED", "NO_MATCH"]
SuppressionReason = Literal[
    "ACTION_SKIPPED_COOLDOWN",
    "ACTION_SKIPPED_RETRY_LIMIT",
    "ACTION_SKIPPED_STANDBY_UNAVAILABLE",
    "ACTION_SKIPPED_STANDBY_FAILURE",
    "ACTION_SKIPPED_INELIGIBLE_TARGET",
    "ACTION_SKIPPED_TERMINAL_INCIDENT",
    "ACTION_SKIPPED_CONCURRENT_RESERVATION",
    "NO_APPLICABLE_POLICY",
]

TERMINAL_INCIDENT_STATUSES: frozenset[str] = frozenset(
    {"RECOVERED", "RECOVERY_FAILED", "MANUAL_INTERVENTION_REQUIRED"}
)
RETRY_COUNTING_ACTION_STATUSES: frozenset[str] = frozenset(
    {"REQUESTED", "RUNNING", "SUCCEEDED", "FAILED"}
)


class IncidentContext(BaseModel):
    """Incident details evaluated by the Recovery Policy Engine."""

    model_config = ConfigDict(extra="ignore")

    incident_id: str = Field(..., min_length=1)
    root_service: str = Field(..., min_length=1)
    failure_type: FailureType
    severity: Severity
    status: IncidentStatus = "DIAGNOSING"
    retry_count: int = Field(default=0, ge=0)
    detected_at: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("incident_id", "root_service")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Identifier must not be empty or whitespace")
        return stripped


class BlastRadiusContext(BaseModel):
    """Dependency analysis output consumed from Dependency Graph (Issue #12)."""

    model_config = ConfigDict(extra="ignore")

    failed_service: str = Field(..., min_length=1)
    is_known_service: bool = True
    is_active_path: bool = True
    is_standby_target: bool = False
    standby_redundancy_lost: bool = False
    impact_scope: str = "ACTIVE_PATH"
    active_inventory: str | None = None
    standby_inventory: str | None = None
    affected_services: list[str] = Field(default_factory=list)


class TargetCircuitBreakerSnapshot(BaseModel):
    """Circuit-breaker state for a single routing target."""

    model_config = ConfigDict(extra="ignore")

    circuit_breaker_state: CircuitBreakerState = "CLOSED"
    failure_count: int = 0
    opened_at: str | None = None
    cooldown_until: str | None = None


class RoutingStateSnapshot(BaseModel):
    """Current inventory routing state snapshot."""

    model_config = ConfigDict(extra="ignore")

    config_id: str = "inventory-routing"
    active_inventory: str = Field(..., min_length=1)
    standby_inventory: str = Field(..., min_length=1)
    targets: dict[str, TargetCircuitBreakerSnapshot] = Field(default_factory=dict)
    cooldown_until: str | None = None
    version: int = 1


class StandbyEligibility(BaseModel):
    """Optional standby health/eligibility signal supplied by the caller."""

    model_config = ConfigDict(extra="forbid")

    target_service: str = Field(..., min_length=1)
    eligible: bool
    reason: str | None = None


class RecoveryPolicy(BaseModel):
    """Structured recovery policy matching autorecover-policies schema."""

    model_config = ConfigDict(extra="ignore")

    policy_id: str = Field(..., min_length=1)
    failure_type: FailureType
    target_service: str = Field(..., min_length=1)
    action_type: ActionType
    max_retries: int = Field(default=2, ge=0)
    cooldown_seconds: int = Field(default=60, ge=0)
    enabled: bool = True
    description: str = ""
    allowed_severities: list[Severity] = Field(
        default_factory=lambda: ["MEDIUM", "HIGH", "CRITICAL"]
    )
    failure_types: list[FailureType] | None = None
    target_services: list[str] | None = None
    require_active_path: bool = True
    priority: int = Field(default=100, ge=0)

    def matches(
        self,
        incident: IncidentContext,
        blast_radius: BlastRadiusContext,
        routing_state: RoutingStateSnapshot | None,
    ) -> bool:
        """Return True if this enabled policy applies to the given incident context."""
        if not self.enabled:
            return False

        accepted_failures = (
            set(self.failure_types) if self.failure_types else {self.failure_type}
        )
        if incident.failure_type not in accepted_failures:
            return False

        if incident.severity not in self.allowed_severities:
            return False

        if self.require_active_path and not blast_radius.is_active_path:
            return False

        if self.target_services:
            candidate_targets = set(self.target_services)
        elif self.target_service == "active-inventory":
            if routing_state is None:
                return False
            candidate_targets = {routing_state.active_inventory}
        else:
            candidate_targets = {self.target_service}

        return incident.root_service in candidate_targets


class RecoveryActionRecord(BaseModel):
    """Canonical RecoveryAction schema matching docs/schemas.md Section 7.2."""

    model_config = ConfigDict(extra="ignore")

    action_id: str = Field(..., min_length=1)
    incident_id: str = Field(..., min_length=1)
    policy_id: str | None = None
    action_type: ActionType
    target_service: str = Field(..., min_length=1)
    status: ActionStatus
    attempt_number: int = Field(..., ge=0)
    idempotency_key: str = Field(..., min_length=1)
    requested_at: str
    started_at: str | None = None
    completed_at: str | None = None
    message: str = ""
    suppression_reason: SuppressionReason | None = None


class RecoveryDecision(BaseModel):
    """Structured decision returned by the Policy Engine to the Recovery Worker."""

    model_config = ConfigDict(extra="forbid")

    decision_id: str = Field(..., min_length=1)
    incident_id: str = Field(..., min_length=1)
    policy_id: str | None = None
    decision_status: DecisionStatus
    executable: bool
    suppression_reason: SuppressionReason | None = None
    action_type: ActionType | None = None
    target_service: str | None = None
    attempt_number: int | None = None
    idempotency_key: str | None = None
    reason: str
    evaluated_at: str
    policy_snapshot: dict[str, Any] = Field(default_factory=dict)
    recovery_action: RecoveryActionRecord | None = None
