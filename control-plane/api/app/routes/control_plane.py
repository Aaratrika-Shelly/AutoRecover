"""Control-Plane health, services, dependency graph, routing, metrics, and simulation routes."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.dependencies import get_topology_and_metrics_service
from app.exceptions import BadRequestError
from app.middleware.auth import require_dashboard_auth, require_operator_auth
from app.models.control_plane import (
    ControlPlaneHealthResponse,
    DependencyGraphResponse,
    EvaluationMode,
    InventoryRoutingResponse,
    MetricsResponse,
    ServicesListResponse,
    SimulationRunResponse,
    StartSimulationRequest,
    StopSimulationRequest,
)
from app.services.topology_and_metrics import TopologyAndMetricsService

router = APIRouter(prefix="/api/v1", tags=["control-plane"])

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


@router.get(
    "/health",
    response_model=ControlPlaneHealthResponse,
    dependencies=[Depends(require_dashboard_auth)],
)
def get_health(
    service: TopologyAndMetricsService = Depends(get_topology_and_metrics_service),
) -> ControlPlaneHealthResponse:
    """Return Control-Plane API health status."""
    return service.get_health()


@router.get(
    "/services",
    response_model=ServicesListResponse,
    dependencies=[Depends(require_dashboard_auth)],
)
def list_services(
    service: TopologyAndMetricsService = Depends(get_topology_and_metrics_service),
) -> ServicesListResponse:
    """Return workload/control-plane services and their current observed health."""
    return service.get_services()


@router.get(
    "/dependency-graph",
    response_model=DependencyGraphResponse,
    dependencies=[Depends(require_dashboard_auth)],
)
def get_dependency_graph(
    service: TopologyAndMetricsService = Depends(get_topology_and_metrics_service),
) -> DependencyGraphResponse:
    """Return the service dependency graph with active routing metadata."""
    return service.get_dependency_graph()


@router.get(
    "/routing/inventory",
    response_model=InventoryRoutingResponse,
    dependencies=[Depends(require_dashboard_auth)],
)
def get_routing_inventory(
    service: TopologyAndMetricsService = Depends(get_topology_and_metrics_service),
) -> InventoryRoutingResponse:
    """Return the current read-only inventory routing configuration."""
    return service.get_routing_inventory()


@router.get(
    "/metrics",
    response_model=MetricsResponse,
    dependencies=[Depends(require_dashboard_auth)],
)
def get_metrics(
    run_id: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    mode: Annotated[EvaluationMode | None, Query()] = None,
    service: TopologyAndMetricsService = Depends(get_topology_and_metrics_service),
) -> MetricsResponse:
    """Retrieve evaluation run metrics with optional run_id and mode filters."""
    if run_id is not None and not _SAFE_ID_RE.match(run_id):
        raise BadRequestError(
            "Invalid run_id format",
            details={"parameter": "run_id"},
        )
    return service.get_metrics(run_id=run_id, mode=mode)


@router.get(
    "/simulations/flash-sale",
    response_model=SimulationRunResponse,
    dependencies=[Depends(require_dashboard_auth)],
)
def get_flash_sale_simulation(
    service: TopologyAndMetricsService = Depends(get_topology_and_metrics_service),
) -> SimulationRunResponse:
    """Return the latest flash-sale simulation status."""
    return service.get_latest_simulation()


@router.post(
    "/simulations/flash-sale",
    response_model=SimulationRunResponse,
    status_code=202,
    dependencies=[Depends(require_operator_auth)],
)
def start_flash_sale_simulation(
    payload: StartSimulationRequest,
    service: TopologyAndMetricsService = Depends(get_topology_and_metrics_service),
) -> SimulationRunResponse:
    """Initiate and persist a flash-sale simulation run (operator-only)."""
    return service.start_simulation(payload)


@router.post(
    "/simulations/flash-sale/stop",
    response_model=SimulationRunResponse,
    dependencies=[Depends(require_operator_auth)],
)
def stop_flash_sale_simulation(
    payload: StopSimulationRequest,
    service: TopologyAndMetricsService = Depends(get_topology_and_metrics_service),
) -> SimulationRunResponse:
    """Stop an active flash-sale simulation run (operator-only)."""
    if not _SAFE_ID_RE.match(payload.run_id):
        raise BadRequestError(
            "Invalid run_id format",
            details={"parameter": "run_id"},
        )
    return service.stop_simulation(payload)
