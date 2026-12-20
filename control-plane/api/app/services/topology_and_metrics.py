"""Service layer for Control-Plane health, services, topology, routing, metrics, and simulations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.config import Settings
from app.exceptions import NotFoundError, StateConflictError
from app.models.control_plane import (
    ControlPlaneHealthResponse,
    DependencyEdgeResponse,
    DependencyGraphResponse,
    EvaluationMode,
    EvaluationRunRecord,
    InventoryRoutingResponse,
    MetricsResponse,
    ServiceHealth,
    ServiceHealthItem,
    ServicesListResponse,
    SimulationRunResponse,
    StartSimulationRequest,
    StopSimulationRequest,
)
from app.models.incidents import IncidentRecord, IncidentStatus
from app.module_loader import load_control_plane_modules
from app.repositories.base import (
    EvaluationRunRepository,
    IncidentRepository,
    RoutingConfigRepository,
)

_ACTIVE_STATUSES: tuple[IncidentStatus, ...] = (
    "DETECTED",
    "DIAGNOSING",
    "RECOVERING",
    "VERIFYING",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TopologyAndMetricsService:
    """Computes live service health, topology snapshots, routing, metrics, and simulation state."""

    def __init__(
        self,
        *,
        settings: Settings,
        incident_repository: IncidentRepository,
        routing_repository: RoutingConfigRepository,
        evaluation_repository: EvaluationRunRepository,
    ) -> None:
        self._settings = settings
        self._incident_repo = incident_repository
        self._routing_repo = routing_repository
        self._eval_repo = evaluation_repository
        self._cp_modules = load_control_plane_modules()

    def get_health(self) -> ControlPlaneHealthResponse:
        return ControlPlaneHealthResponse(
            status="healthy",
            service="autorecover-api",
            timestamp=_utc_now_iso(),
        )

    def _load_active_incidents_by_service(self) -> dict[str, IncidentRecord]:
        by_service: dict[str, IncidentRecord] = {}
        for status in _ACTIVE_STATUSES:
            incidents, _ = self._incident_repo.list_incidents(
                limit=50,
                status=status,
            )
            for inc in incidents:
                existing = by_service.get(inc.root_service)
                if existing is None or inc.updated_at > existing.updated_at:
                    by_service[inc.root_service] = inc
        return by_service

    @staticmethod
    def _derive_service_health(
        *,
        service_id: str,
        active_incidents: dict[str, IncidentRecord],
        routing: InventoryRoutingResponse | None,
    ) -> ServiceHealth:
        incident = active_incidents.get(service_id)
        if incident is not None:
            if incident.severity == "CRITICAL" or incident.failure_type in {
                "UNAVAILABLE",
                "HIGH_ERROR_RATE",
            }:
                return "unhealthy"
            return "degraded"

        if routing is not None:
            target_state = routing.targets.get(service_id)
            if target_state is not None:
                if target_state.circuit_breaker_state == "OPEN":
                    return "unhealthy"
                if target_state.circuit_breaker_state == "HALF_OPEN":
                    return "degraded"
                return "healthy"

            if service_id in {"inventory-router", "order-service"}:
                active_inv = routing.active_inventory
                if active_inv in active_incidents:
                    return "degraded"
                active_cb = routing.targets.get(active_inv)
                if active_cb and active_cb.circuit_breaker_state == "OPEN":
                    return "degraded"
            return "healthy"

        return "unknown"

    def _build_nodes_and_edges(
        self,
    ) -> tuple[list[ServiceHealthItem], list[DependencyEdgeResponse]]:
        dep_mod = self._cp_modules.dependency_graph
        spec = dep_mod.get_default_topology_spec()
        routing = self._routing_repo.get_routing_config()
        active_incidents = self._load_active_incidents_by_service()
        observed_at = _utc_now_iso()

        nodes: list[ServiceHealthItem] = []
        for node in spec.nodes:
            health = self._derive_service_health(
                service_id=node.id,
                active_incidents=active_incidents,
                routing=routing,
            )
            metadata = dict(node.metadata)
            if routing is not None and node.id in {"inventory-a", "inventory-b"}:
                metadata["active_target"] = node.id == routing.active_inventory
            nodes.append(
                ServiceHealthItem(
                    id=node.id,
                    name=node.name,
                    type=node.type,
                    health=health,
                    observed_at=observed_at,
                    metadata=metadata,
                )
            )

        active_inventory = routing.active_inventory if routing is not None else None
        edges: list[DependencyEdgeResponse] = []
        for edge in spec.edges:
            edge_meta = dict(edge.metadata)
            if edge.relationship == "routes_to" and active_inventory is not None:
                edge_meta["active"] = edge.target == active_inventory
            edges.append(
                DependencyEdgeResponse(
                    source=edge.source,
                    target=edge.target,
                    relationship=edge.relationship,
                    metadata=edge_meta,
                )
            )

        return nodes, edges

    def get_services(self) -> ServicesListResponse:
        nodes, _ = self._build_nodes_and_edges()
        return ServicesListResponse(services=nodes)

    def get_dependency_graph(self) -> DependencyGraphResponse:
        nodes, edges = self._build_nodes_and_edges()
        return DependencyGraphResponse(nodes=nodes, edges=edges)

    def get_routing_inventory(self) -> InventoryRoutingResponse:
        routing = self._routing_repo.get_routing_config()
        if routing is None:
            raise NotFoundError(
                "Inventory routing configuration was not found",
                details={"config_id": self._settings.routing_config_id},
            )
        return routing

    def get_metrics(
        self,
        *,
        run_id: str | None = None,
        mode: EvaluationMode | None = None,
    ) -> MetricsResponse:
        if run_id is not None:
            run = self._eval_repo.get_run(run_id)
            if run is None:
                raise NotFoundError(
                    f"Evaluation run not found: {run_id}",
                    details={"run_id": run_id},
                )
            if mode is not None and run.mode != mode:
                return MetricsResponse(runs=[])
            return MetricsResponse(runs=[run])

        runs = self._eval_repo.list_runs(mode=mode, limit=50)
        return MetricsResponse(runs=runs)

    def start_simulation(self, req: StartSimulationRequest) -> SimulationRunResponse:
        existing_runs = self._eval_repo.list_runs(limit=10)
        for existing in existing_runs:
            if existing.status in {"STARTED", "RUNNING"}:
                raise StateConflictError(
                    f"Simulation run '{existing.run_id}' is already in progress",
                    details={"run_id": existing.run_id, "status": existing.status},
                )

        now_iso = _utc_now_iso()
        run_id = f"sim-{req.mode.lower()}-{uuid4().hex[:8]}"
        total_requests = req.requests_per_second * req.duration_seconds
        traffic_profile: dict[str, Any] = {
            "generator": "control-plane-api",
            "requests_per_second": req.requests_per_second,
            "duration_seconds": req.duration_seconds,
            "total_requests": total_requests,
        }
        fault_scenario: dict[str, Any] = {
            "target_service": req.target_service,
            "fault_type": req.fault_type,
            "injected_at": now_iso,
        }
        record = EvaluationRunRecord(
            run_id=run_id,
            mode=req.mode,
            status="STARTED",
            started_at=now_iso,
            traffic_profile=traffic_profile,
            fault_scenario=fault_scenario,
        )
        self._eval_repo.put_run(record)
        return SimulationRunResponse(
            run_id=run_id,
            mode=req.mode,
            status="STARTED",
            started_at=now_iso,
            traffic_profile=traffic_profile,
            fault_scenario=fault_scenario,
            message="Flash-sale evaluation run initiated",
        )

    def stop_simulation(self, req: StopSimulationRequest) -> SimulationRunResponse:
        existing = self._eval_repo.get_run(req.run_id)
        if existing is None:
            raise NotFoundError(
                f"Simulation run not found: {req.run_id}",
                details={"run_id": req.run_id},
            )
        if existing.status in {"STOPPED", "COMPLETED", "FAILED"}:
            return SimulationRunResponse(
                run_id=existing.run_id,
                mode=existing.mode,
                status=existing.status,
                started_at=existing.started_at,
                completed_at=existing.completed_at,
                traffic_profile=existing.traffic_profile,
                fault_scenario=existing.fault_scenario,
                message=f"Simulation run '{existing.run_id}' is already {existing.status}",
            )

        now_iso = _utc_now_iso()
        updated = self._eval_repo.update_run_status(
            run_id=req.run_id,
            status="STOPPED",
            completed_at=now_iso,
        )
        resolved = updated or existing
        return SimulationRunResponse(
            run_id=resolved.run_id,
            mode=resolved.mode,
            status=resolved.status,
            started_at=resolved.started_at,
            completed_at=resolved.completed_at,
            traffic_profile=resolved.traffic_profile,
            fault_scenario=resolved.fault_scenario,
            message="Flash-sale simulation stopped",
        )

    def get_latest_simulation(self) -> SimulationRunResponse:
        runs = self._eval_repo.list_runs(limit=1)
        if not runs:
            return SimulationRunResponse(
                run_id="",
                mode=None,
                status="IDLE",
                message="No flash-sale simulation has been initiated yet",
            )
        latest = runs[0]
        return SimulationRunResponse(
            run_id=latest.run_id,
            mode=latest.mode,
            status=latest.status,
            started_at=latest.started_at,
            completed_at=latest.completed_at,
            traffic_profile=latest.traffic_profile,
            fault_scenario=latest.fault_scenario,
            message=f"Latest simulation run is {latest.status}",
        )
