"""Incident retrieval and incident-scoped recovery history routes."""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.dependencies import get_incident_query_service
from app.exceptions import BadRequestError
from app.middleware.auth import require_dashboard_auth
from app.models.actions import IncidentActionsResponse
from app.models.incidents import (
    IncidentDetailResponse,
    IncidentListResponse,
    IncidentStatus,
    SeverityLevel,
)
from app.services.incident_query import IncidentQueryService

router = APIRouter(
    prefix="/api/v1/incidents",
    tags=["incidents"],
    dependencies=[Depends(require_dashboard_auth)],
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def _validate_identifier(value: str, name: str) -> str:
    if not _SAFE_ID_RE.match(value):
        raise BadRequestError(
            f"Invalid {name} format",
            details={"parameter": name},
        )
    return value


@router.get("", response_model=IncidentListResponse)
def list_incidents(
    status: Annotated[IncidentStatus | None, Query()] = None,
    root_service: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    severity: Annotated[SeverityLevel | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    next_token: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
    service: IncidentQueryService = Depends(get_incident_query_service),
) -> IncidentListResponse:
    """List incidents using bounded GSI queries (no table scans)."""
    return service.list_incidents(
        status=status,
        root_service=root_service.strip() if root_service else None,
        severity=severity,
        limit=limit,
        next_token=next_token,
    )


@router.get("/{incident_id}", response_model=IncidentDetailResponse)
def get_incident_detail(
    incident_id: Annotated[str, Path(min_length=1, max_length=128)],
    service: IncidentQueryService = Depends(get_incident_query_service),
) -> IncidentDetailResponse:
    """Retrieve a single incident record and its append-only audit timeline."""
    validated_id = _validate_identifier(incident_id, "incident_id")
    return service.get_incident_detail(validated_id)


@router.get("/{incident_id}/actions", response_model=IncidentActionsResponse)
def list_incident_actions(
    incident_id: Annotated[str, Path(min_length=1, max_length=128)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    next_token: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
    service: IncidentQueryService = Depends(get_incident_query_service),
) -> IncidentActionsResponse:
    """Retrieve bounded recovery-action history (including suppressed decisions)."""
    validated_id = _validate_identifier(incident_id, "incident_id")
    return service.list_incident_actions(
        incident_id=validated_id,
        limit=limit,
        next_token=next_token,
    )
