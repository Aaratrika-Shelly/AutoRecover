"""Pydantic models for EventBridge alarm ingestion and normalized events."""

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

AlarmStateValue = Literal["ALARM", "OK", "INSUFFICIENT_DATA"]
FailureType = Literal[
    "HIGH_LATENCY",
    "UNAVAILABLE",
    "HIGH_ERROR_RATE",
    "THROTTLING",
    "QUEUE_BACKLOG",
    "UNKNOWN",
]
SeverityLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


class CloudWatchAlarmState(BaseModel):
    """Current CloudWatch alarm state block inside EventBridge detail."""

    model_config = ConfigDict(extra="ignore")

    value: AlarmStateValue
    reason: str = ""
    timestamp: str | None = None


class CloudWatchAlarmPreviousState(BaseModel):
    """Previous CloudWatch alarm state block inside EventBridge detail."""

    model_config = ConfigDict(extra="ignore")

    value: AlarmStateValue


class CloudWatchAlarmDetail(BaseModel):
    """EventBridge CloudWatch Alarm State Change detail object."""

    model_config = ConfigDict(extra="ignore")

    alarmName: str = Field(min_length=1)
    state: CloudWatchAlarmState
    previousState: CloudWatchAlarmPreviousState | None = None
    configuration: dict[str, Any] = Field(default_factory=dict)


class EventBridgeAlarmEvent(BaseModel):
    """Raw AWS EventBridge CloudWatch Alarm State Change envelope."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    id: str = Field(min_length=1)
    source: Literal["aws.cloudwatch"]
    detail_type: Literal["CloudWatch Alarm State Change"] = Field(alias="detail-type")
    time: str = Field(min_length=1)
    detail: CloudWatchAlarmDetail


class OperatorRecoveryEvent(BaseModel):
    """Operator-triggered recovery action invocation from Control-Plane API."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    source: Literal["autorecover.control_plane_api"]
    detail_type: Literal["Operator Recovery Action Requested"] = Field(
        alias="detail-type"
    )
    action_id: str = Field(min_length=1)
    incident_id: str = Field(min_length=1)
    action_type: Literal[
        "INVENTORY_FAILOVER",
        "OPEN_CIRCUIT_BREAKER",
        "QUEUE_BACKLOG_MITIGATION",
        "TRAFFIC_THROTTLING",
    ]
    target_service: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    requested_by: str = "operator"


class NormalisedIncidentEvent(BaseModel):
    """Provider-agnostic internal incident event schema (docs/schemas.md)."""

    event_id: str = Field(min_length=1)
    event_type: Literal["SERVICE_HEALTH_CHANGED", "SIMULATION_TRIGGERED"] = (
        "SERVICE_HEALTH_CHANGED"
    )
    source: str = Field(min_length=1)
    occurred_at: str = Field(min_length=1)
    root_service: str = Field(min_length=1)
    failure_type: FailureType
    severity: SeverityLevel
    deduplication_key: str = Field(min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)


class IngestionOutcome(BaseModel):
    """Structured result emitted by the Recovery Worker ingestion entrypoint."""

    status: Literal[
        "PROCESSED",
        "DUPLICATE_IGNORED",
        "IGNORED_UNSUPPORTED",
        "INVALID_EVENT",
    ]
    event_id: str | None = None
    deduplication_key: str | None = None
    normalized_event: NormalisedIncidentEvent | None = None
    orchestration: dict[str, Any] | None = None
    reason: str | None = None
