"""Read-only orchestration for bounded incident and recovery-action queries."""

from app.exceptions import NotFoundError
from app.models.actions import IncidentActionsResponse, RecoveryActionRecord
from app.models.incidents import (
    IncidentDetailResponse,
    IncidentListResponse,
    IncidentStatus,
    SeverityLevel,
)
from app.repositories.base import IncidentRepository, RecoveryActionRepository


class IncidentQueryService:
    """Queries persisted incidents, audit timelines, and recovery actions."""

    def __init__(
        self,
        *,
        incident_repository: IncidentRepository,
        action_repository: RecoveryActionRepository,
    ) -> None:
        self._incident_repository = incident_repository
        self._action_repository = action_repository

    def list_incidents(
        self,
        *,
        status: IncidentStatus | None = None,
        root_service: str | None = None,
        severity: SeverityLevel | None = None,
        limit: int = 20,
        next_token: str | None = None,
    ) -> IncidentListResponse:
        """Fetch a bounded page of incidents and apply secondary filters in memory."""
        incidents, out_token = self._incident_repository.list_incidents(
            limit=limit,
            status=status,
            next_token=next_token,
        )

        # Secondary filters operate strictly on the bounded GSI result set.
        if root_service is not None:
            incidents = [inc for inc in incidents if inc.root_service == root_service]
        if severity is not None:
            incidents = [inc for inc in incidents if inc.severity == severity]

        return IncidentListResponse(incidents=incidents, next_token=out_token)

    def get_incident_detail(self, incident_id: str) -> IncidentDetailResponse:
        """Return an incident and its chronological append-only audit timeline."""
        incident = self._incident_repository.get_incident(incident_id)
        if incident is None:
            raise NotFoundError(
                f"Incident not found: {incident_id}",
                details={"incident_id": incident_id},
            )
        audit_logs = self._incident_repository.list_audit_logs(incident_id)
        return IncidentDetailResponse(incident=incident, audit_logs=audit_logs)

    def get_recovery_action(self, action_id: str) -> RecoveryActionRecord:
        """Return a single persisted recovery action record."""
        action = self._action_repository.get_action(action_id)
        if action is None:
            raise NotFoundError(
                f"Recovery action not found: {action_id}",
                details={"action_id": action_id},
            )
        return action

    def list_incident_actions(
        self,
        *,
        incident_id: str,
        limit: int = 20,
        next_token: str | None = None,
    ) -> IncidentActionsResponse:
        """Return bounded recovery action history (including suppressed decisions)."""
        incident = self._incident_repository.get_incident(incident_id)
        if incident is None:
            raise NotFoundError(
                f"Incident not found: {incident_id}",
                details={"incident_id": incident_id},
            )
        actions, out_token = self._action_repository.list_actions_for_incident(
            incident_id=incident_id,
            limit=limit,
            next_token=next_token,
        )
        return IncidentActionsResponse(
            incident_id=incident_id,
            actions=actions,
            next_token=out_token,
        )
