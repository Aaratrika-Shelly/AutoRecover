"""Protocol definitions decoupling FastAPI services from DynamoDB."""

from typing import Any, Protocol

from app.models.actions import RecoveryActionRecord
from app.models.control_plane import (
    EvaluationMode,
    EvaluationRunRecord,
    InventoryRoutingResponse,
)
from app.models.incidents import AuditLogRecord, IncidentRecord, IncidentStatus


class IncidentRepository(Protocol):
    """Access to incidents and append-only audit timelines."""

    def get_incident(self, incident_id: str) -> IncidentRecord | None:
        """Fetch a single incident record by primary key."""
        ...

    def list_incidents(
        self,
        *,
        limit: int,
        status: IncidentStatus | None = None,
        next_token: str | None = None,
    ) -> tuple[list[IncidentRecord], str | None]:
        """Run a bounded GSI query on gsi-status-updated (never Scan)."""
        ...

    def list_audit_logs(self, incident_id: str) -> list[AuditLogRecord]:
        """Return the chronological append-only audit timeline for an incident."""
        ...

    def append_audit_log(
        self,
        *,
        incident_id: str,
        operation: str,
        outcome: str,
        occurred_at: str,
        actor: str = "operator",
        action_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditLogRecord:
        """Write an append-only audit log entry."""
        ...


class RecoveryActionRepository(Protocol):
    """Access to persisted recovery action records."""

    def get_action(self, action_id: str) -> RecoveryActionRecord | None:
        """Fetch a single recovery action record by primary key."""
        ...

    def list_actions_for_incident(
        self,
        *,
        incident_id: str,
        limit: int,
        next_token: str | None = None,
    ) -> tuple[list[RecoveryActionRecord], str | None]:
        """Query recovery actions for an incident using gsi-incident-id."""
        ...

    def find_action_by_operator_key(
        self,
        *,
        incident_id: str,
        operator_idempotency_key: str,
    ) -> RecoveryActionRecord | None:
        """Look up an operator-requested action on an incident by idempotency key."""
        ...

    def attach_operator_idempotency_key(
        self,
        *,
        action_id: str,
        operator_idempotency_key: str,
    ) -> None:
        """Record the operator idempotency key onto a reserved REQUESTED action."""
        ...


class RoutingConfigRepository(Protocol):
    """Read-only access to shared inventory routing configuration."""

    def get_routing_config(self) -> InventoryRoutingResponse | None:
        """Read autorecover-routing-config with ConsistentRead=True."""
        ...


class EvaluationRunRepository(Protocol):
    """Access to evaluation and flash-sale simulation run records."""

    def get_run(self, run_id: str) -> EvaluationRunRecord | None:
        """Fetch a single evaluation run by primary key."""
        ...

    def list_runs(
        self,
        *,
        mode: EvaluationMode | None = None,
        limit: int = 50,
    ) -> list[EvaluationRunRecord]:
        """Query bounded evaluation runs via gsi-mode-started (no Scans)."""
        ...

    def put_run(self, run: EvaluationRunRecord) -> EvaluationRunRecord:
        """Persist a new simulation/evaluation run record."""
        ...

    def update_run_status(
        self,
        *,
        run_id: str,
        status: str,
        completed_at: str | None = None,
    ) -> EvaluationRunRecord | None:
        """Update status and completion time on an existing run."""
        ...
