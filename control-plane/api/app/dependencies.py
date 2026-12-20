"""FastAPI dependency providers for settings, repositories, and services."""

from typing import Any

from fastapi import Depends, Request

from app.config import Settings
from app.repositories.base import (
    EvaluationRunRepository,
    IncidentRepository,
    RecoveryActionRepository,
    RoutingConfigRepository,
)
from app.services.incident_query import IncidentQueryService
from app.services.operator_recovery import OperatorRecoveryService
from app.services.topology_and_metrics import TopologyAndMetricsService


def get_settings(request: Request) -> Settings:
    """Return Settings attached to the FastAPI app state."""
    return request.app.state.settings


def get_incident_repository(request: Request) -> IncidentRepository:
    """Return the configured IncidentRepository instance."""
    return request.app.state.incident_repository


def get_action_repository(request: Request) -> RecoveryActionRepository:
    """Return the configured RecoveryActionRepository instance."""
    return request.app.state.action_repository


def get_routing_repository(request: Request) -> RoutingConfigRepository:
    """Return the configured RoutingConfigRepository instance."""
    return request.app.state.routing_repository


def get_evaluation_repository(request: Request) -> EvaluationRunRepository:
    """Return the configured EvaluationRunRepository instance."""
    return request.app.state.evaluation_repository


def get_incident_query_service(
    incident_repository: IncidentRepository = Depends(get_incident_repository),
    action_repository: RecoveryActionRepository = Depends(get_action_repository),
) -> IncidentQueryService:
    """Build an IncidentQueryService from injected repositories."""
    return IncidentQueryService(
        incident_repository=incident_repository,
        action_repository=action_repository,
    )


def get_topology_and_metrics_service(
    settings: Settings = Depends(get_settings),
    incident_repository: IncidentRepository = Depends(get_incident_repository),
    routing_repository: RoutingConfigRepository = Depends(get_routing_repository),
    evaluation_repository: EvaluationRunRepository = Depends(get_evaluation_repository),
) -> TopologyAndMetricsService:
    """Build a TopologyAndMetricsService from injected repositories."""
    return TopologyAndMetricsService(
        settings=settings,
        incident_repository=incident_repository,
        routing_repository=routing_repository,
        evaluation_repository=evaluation_repository,
    )


def get_operator_recovery_service(
    request: Request,
    settings: Settings = Depends(get_settings),
    incident_repository: IncidentRepository = Depends(get_incident_repository),
    action_repository: RecoveryActionRepository = Depends(get_action_repository),
    routing_repository: RoutingConfigRepository = Depends(get_routing_repository),
) -> OperatorRecoveryService:
    """Build an OperatorRecoveryService with injected AWS clients/resources."""
    dynamodb_resource: Any | None = getattr(request.app.state, "dynamodb_resource", None)
    dynamodb_client: Any | None = getattr(request.app.state, "dynamodb_client", None)
    lambda_client: Any | None = getattr(request.app.state, "lambda_client", None)
    return OperatorRecoveryService(
        settings=settings,
        incident_repository=incident_repository,
        action_repository=action_repository,
        routing_repository=routing_repository,
        dynamodb_resource=dynamodb_resource,
        dynamodb_client=dynamodb_client,
        lambda_client=lambda_client,
    )
