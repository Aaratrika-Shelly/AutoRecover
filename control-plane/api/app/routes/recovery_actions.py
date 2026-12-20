"""Recovery action detail retrieval and operator trigger routes."""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.dependencies import get_incident_query_service, get_operator_recovery_service
from app.exceptions import BadRequestError
from app.middleware.auth import require_dashboard_auth, require_operator_auth
from app.models.actions import (
    ManualRecoveryActionRequest,
    ManualRecoveryActionResponse,
    RecoveryActionRecord,
)
from app.services.incident_query import IncidentQueryService
from app.services.operator_recovery import OperatorRecoveryService

router = APIRouter(
    prefix="/api/v1/recovery/actions",
    tags=["recovery-actions"],
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


@router.get(
    "/{action_id}",
    response_model=RecoveryActionRecord,
    dependencies=[Depends(require_dashboard_auth)],
)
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


@router.post(
    "",
    response_model=ManualRecoveryActionResponse,
    status_code=202,
    dependencies=[Depends(require_operator_auth)],
)
def request_manual_recovery(
    payload: ManualRecoveryActionRequest,
    service: OperatorRecoveryService = Depends(get_operator_recovery_service),
) -> ManualRecoveryActionResponse:
    """Trigger a guardrailed manual recovery action as an authenticated operator."""
    if not _SAFE_ID_RE.match(payload.incident_id):
        raise BadRequestError(
            "Invalid incident_id format",
            details={"parameter": "incident_id"},
        )
    return service.request_manual_recovery(payload)
