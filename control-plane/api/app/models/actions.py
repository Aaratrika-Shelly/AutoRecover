"""Recovery action response models matching docs/schemas.md Section 7.2 & PR #28."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ActionType = Literal[
    "INVENTORY_FAILOVER",
    "OPEN_CIRCUIT_BREAKER",
    "QUEUE_BACKLOG_MITIGATION",
    "TRAFFIC_THROTTLING",
]

ActionStatus = Literal[
    "REQUESTED",
    "RUNNING",
    "SUCCEEDED",
    "FAILED",
    "REJECTED",
]


class RecoveryActionRecord(BaseModel):
    """Persisted recovery action record (including suppressed REJECTED evaluations)."""

    model_config = ConfigDict(extra="ignore")

    action_id: str = Field(min_length=1)
    incident_id: str = Field(min_length=1)
    policy_id: str | None = None
    action_type: ActionType
    target_service: str = Field(min_length=1)
    status: ActionStatus
    attempt_number: int = Field(ge=0)
    idempotency_key: str = Field(min_length=1)
    operator_idempotency_key: str | None = None
    requested_at: str
    started_at: str | None = None
    completed_at: str | None = None
    message: str = ""
    suppression_reason: str | None = None


class IncidentActionsResponse(BaseModel):
    """Paginated recovery-history response for GET /api/v1/incidents/{incident_id}/actions."""

    incident_id: str
    actions: list[RecoveryActionRecord]
    next_token: str | None = None


class ManualRecoveryActionRequest(BaseModel):
    """Request body for POST /api/v1/recovery/actions (docs/api-contracts.md §4.7)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    incident_id: str = Field(min_length=1, max_length=128)
    action_type: ActionType
    target_service: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=256)


class ManualRecoveryActionResponse(BaseModel):
    """Response body for POST /api/v1/recovery/actions (202 Accepted)."""

    action_id: str
    incident_id: str
    status: ActionStatus
    message: str
