"""Recovery action detail retrieval routes."""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.dependencies import get_incident_query_service
from app.exceptions import BadRequestError
from app.middleware.auth import require_dashboard_auth
from app.models.actions import RecoveryActionRecord
from app.services.incident_query import IncidentQueryService

router = APIRouter(
    prefix="/api/v1/recovery/actions",
    tags=["recovery-actions"],
    dependencies=[Depends(require_dashboard_auth)],
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


@router.get("/{action_id}", response_model=RecoveryActionRecord)
def get_recovery_action(
    action_id: Annotated[str, Path(min_length=1, max_length=128)],
    service: IncidentQueryService = Depends(get_incident_query_service),
) -> RecoveryActionRecord:
    """Retrieve a single persisted recovery action record by action_id."""
    if not _SAFE_ID_RE.match(action_id):
        raise BadRequestError(
            "Invalid action_id format",
            details={"parameter": "action_id"},
        )
    return service.get_recovery_action(action_id)
