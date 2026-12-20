"""Protocol definitions decoupling FastAPI services from DynamoDB."""

from typing import Protocol

from app.models.actions import RecoveryActionRecord
from app.models.incidents import AuditLogRecord, IncidentRecord, IncidentStatus


class IncidentRepository(Protocol):
    """Read-only access to incidents and append-only audit timelines."""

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


class RecoveryActionRepository(Protocol):
    """Read-only access to persisted recovery action records."""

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
