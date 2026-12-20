"""Incident and audit-log response models matching docs/schemas.md Sections 6 & 8."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

IncidentStatus = Literal[
    "DETECTED",
    "DIAGNOSING",
    "RECOVERING",
    "VERIFYING",
    "RECOVERED",
    "RECOVERY_FAILED",
    "MANUAL_INTERVENTION_REQUIRED",
]

FailureType = Literal[
    "HIGH_LATENCY",
    "UNAVAILABLE",
    "HIGH_ERROR_RATE",
    "THROTTLING",
    "QUEUE_BACKLOG",
    "UNKNOWN",
]

SeverityLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]

ALL_INCIDENT_STATUSES: tuple[IncidentStatus, ...] = (
    "DETECTED",
    "DIAGNOSING",
    "RECOVERING",
    "VERIFYING",
    "RECOVERED",
    "RECOVERY_FAILED",
    "MANUAL_INTERVENTION_REQUIRED",
)


class IncidentRecord(BaseModel):
    """Canonical incident record (docs/schemas.md Section 6)."""

    model_config = ConfigDict(extra="ignore")

    incident_id: str = Field(min_length=1)
    root_service: str = Field(min_length=1)
    failure_type: FailureType
    severity: SeverityLevel
    status: IncidentStatus
    blast_radius: list[str] = Field(default_factory=list)
    recovery_action_id: str | None = None
    retry_count: int = Field(default=0, ge=0)
    summary: str | None = None
    detected_at: str
    updated_at: str
    resolved_at: str | None = None


class AuditLogRecord(BaseModel):
    """Append-only audit record (docs/schemas.md Section 8)."""

    model_config = ConfigDict(extra="ignore")

    audit_id: str = Field(min_length=1)
    incident_id: str = Field(min_length=1)
    action_id: str | None = None
    actor: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    occurred_at: str
    outcome: str = Field(min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)


class IncidentListResponse(BaseModel):
    """Paginated response for GET /api/v1/incidents."""

    incidents: list[IncidentRecord]
    next_token: str | None = None


class IncidentDetailResponse(BaseModel):
    """Response for GET /api/v1/incidents/{incident_id}."""

    incident: IncidentRecord
    audit_logs: list[AuditLogRecord]
