"""FastAPI dependency providers for settings, repositories, and services."""

from fastapi import Depends, Request

from app.config import Settings
from app.repositories.base import IncidentRepository, RecoveryActionRepository
from app.services.incident_query import IncidentQueryService


def get_settings(request: Request) -> Settings:
    """Return Settings attached to the FastAPI app state."""
    return request.app.state.settings


def get_incident_repository(request: Request) -> IncidentRepository:
    """Return the configured IncidentRepository instance."""
    return request.app.state.incident_repository


def get_action_repository(request: Request) -> RecoveryActionRepository:
    """Return the configured RecoveryActionRepository instance."""
    return request.app.state.action_repository


def get_incident_query_service(
    incident_repository: IncidentRepository = Depends(get_incident_repository),
    action_repository: RecoveryActionRepository = Depends(get_action_repository),
) -> IncidentQueryService:
    """Build an IncidentQueryService from injected repositories."""
    return IncidentQueryService(
        incident_repository=incident_repository,
        action_repository=action_repository,
    )
