"""Pydantic schemas for Control-Plane health, services, topology, routing, metrics, and simulations."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ServiceHealth = Literal["healthy", "degraded", "unhealthy", "unknown"]
CircuitBreakerState = Literal["CLOSED", "OPEN", "HALF_OPEN"]
EvaluationMode = Literal["BASELINE", "AUTORECOVER"]


class ControlPlaneHealthResponse(BaseModel):
    """Response for GET /api/v1/health."""

    status: Literal["healthy"] = "healthy"
    service: str = "autorecover-api"
    timestamp: str


class ServiceHealthItem(BaseModel):
    """Service node health status item for GET /api/v1/services."""

    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    type: str
    health: ServiceHealth
    observed_at: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ServicesListResponse(BaseModel):
    """Response for GET /api/v1/services."""

    services: list[ServiceHealthItem]


class DependencyEdgeResponse(BaseModel):
    """Directed edge in GET /api/v1/dependency-graph."""

    model_config = ConfigDict(extra="ignore")

    source: str
    target: str
    relationship: Literal["depends_on", "routes_to", "publishes_to", "consumes_from"]
    metadata: dict[str, Any] = Field(default_factory=dict)


class DependencyGraphResponse(BaseModel):
    """Response for GET /api/v1/dependency-graph."""

    nodes: list[ServiceHealthItem]
    edges: list[DependencyEdgeResponse]


class TargetCircuitBreakerResponse(BaseModel):
    """Per-target circuit breaker snapshot in routing config."""

    model_config = ConfigDict(extra="ignore")

    circuit_breaker_state: CircuitBreakerState = "CLOSED"
    failure_count: int = 0
    opened_at: str | None = None
    cooldown_until: str | None = None


class InventoryRoutingResponse(BaseModel):
    """Read-only routing configuration response for GET /api/v1/routing/inventory."""

    model_config = ConfigDict(extra="ignore")

    config_id: str = "inventory-routing"
    active_inventory: str
    standby_inventory: str
    targets: dict[str, TargetCircuitBreakerResponse] = Field(default_factory=dict)
    cooldown_until: str | None = None
    version: int = 1
    updated_at: str | None = None
    updated_by: str | None = None
    reason: str | None = None


class EvaluationRunRecord(BaseModel):
    """Evaluation / simulation run metrics record (docs/schemas.md §10)."""

    model_config = ConfigDict(extra="ignore")

    run_id: str = Field(min_length=1)
    mode: EvaluationMode
    status: str = "COMPLETED"
    started_at: str
    completed_at: str | None = None
    traffic_profile: dict[str, Any] = Field(default_factory=dict)
    fault_scenario: dict[str, Any] = Field(default_factory=dict)
    mttd_seconds: float | None = None
    mttr_seconds: float | None = None
    checkout_success_rate: float | None = None
    failed_orders: int | None = None
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    service_availability: float | None = None
    recovery_success_rate: float | None = None
    blast_radius_count: int | None = None


class MetricsResponse(BaseModel):
    """Response for GET /api/v1/metrics."""

    runs: list[EvaluationRunRecord]


class StartSimulationRequest(BaseModel):
    """Request body for POST /api/v1/simulations/flash-sale."""

    model_config = ConfigDict(str_strip_whitespace=True)

    mode: EvaluationMode = "AUTORECOVER"
    requests_per_second: int = Field(default=40, ge=1, le=500)
    duration_seconds: int = Field(default=60, ge=5, le=1800)
    fault_type: Literal["LATENCY", "UNAVAILABLE", "ERROR_RATE"] = "LATENCY"
    target_service: Literal["inventory-a", "inventory-b"] = "inventory-a"


class StopSimulationRequest(BaseModel):
    """Request body for POST /api/v1/simulations/flash-sale/stop."""

    model_config = ConfigDict(str_strip_whitespace=True)

    run_id: str = Field(min_length=1, max_length=128)


class SimulationRunResponse(BaseModel):
    """Response for flash-sale simulation control and status endpoints."""

    run_id: str
    mode: EvaluationMode | None = None
    status: str
    started_at: str | None = None
    completed_at: str | None = None
    traffic_profile: dict[str, Any] = Field(default_factory=dict)
    fault_scenario: dict[str, Any] = Field(default_factory=dict)
    message: str
