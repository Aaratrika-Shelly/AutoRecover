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
