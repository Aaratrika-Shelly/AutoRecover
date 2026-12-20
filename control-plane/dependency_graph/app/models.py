"""Pydantic data contracts for service dependency graphs, routing state, and blast radius."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HealthStatus = Literal["healthy", "degraded", "unhealthy", "unknown"]
EdgeRelationship = Literal["depends_on", "routes_to", "publishes_to", "consumes_from"]
CircuitBreakerState = Literal["CLOSED", "OPEN", "HALF_OPEN"]
ImpactScope = Literal[
    "ACTIVE_PATH",
    "STANDBY_CAPACITY",
    "NO_UPSTREAM_DEPENDENTS",
    "DECOUPLED_ASYNC",
    "UNKNOWN_SERVICE",
]


class ServiceNode(BaseModel):
    """Represents a service or infrastructure component in the dependency graph."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    type: str = Field(default="workload", min_length=1)
    health: HealthStatus = "unknown"
    observed_at: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("id", "name", "type")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Value must not be empty or whitespace")
        return stripped


class DependencyEdge(BaseModel):
    """Directed dependency edge following caller/dependent -> target convention."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(..., min_length=1)
    target: str = Field(..., min_length=1)
    relationship: EdgeRelationship
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source", "target")
    @classmethod
    def _strip_endpoint(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Edge endpoint must not be empty or whitespace")
        return stripped


class DependencyGraphSpec(BaseModel):
    """Validated static dependency graph specification."""

    model_config = ConfigDict(extra="forbid")

    nodes: list[ServiceNode] = Field(..., min_length=1)
    edges: list[DependencyEdge] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_graph_integrity(self) -> "DependencyGraphSpec":
        node_ids: set[str] = set()
        for node in self.nodes:
            if node.id in node_ids:
                raise ValueError(f"Duplicate service node id: '{node.id}'")
            node_ids.add(node.id)

        seen_edges: set[tuple[str, str, EdgeRelationship]] = set()
        for edge in self.edges:
            if edge.source == edge.target:
                raise ValueError(f"Self-loop edge is not allowed: '{edge.source}'")
            if edge.source not in node_ids:
                raise ValueError(f"Edge source '{edge.source}' does not exist in nodes")
            if edge.target not in node_ids:
                raise ValueError(f"Edge target '{edge.target}' does not exist in nodes")
            edge_key = (edge.source, edge.target, edge.relationship)
            if edge_key in seen_edges:
                raise ValueError(
                    f"Duplicate edge: {edge.source} -[{edge.relationship}]-> {edge.target}"
                )
            seen_edges.add(edge_key)

        return self


class TargetCircuitBreakerState(BaseModel):
    """Per-target circuit-breaker state stored in autorecover-routing-config."""

    model_config = ConfigDict(extra="ignore")

    circuit_breaker_state: CircuitBreakerState = "CLOSED"
    failure_count: int = 0
    opened_at: str | None = None
    cooldown_until: str | None = None


class RoutingConfig(BaseModel):
    """Routing configuration snapshot from autorecover-routing-config."""

    model_config = ConfigDict(extra="ignore")

    config_id: str = "inventory-routing"
    active_inventory: str = Field(..., min_length=1)
    standby_inventory: str = Field(..., min_length=1)
    targets: dict[str, TargetCircuitBreakerState] = Field(default_factory=dict)
    active_incident_id: str | None = None
    lock_expires_at: str | None = None
    cooldown_until: str | None = None
    version: int = 1
    updated_at: str | None = None
    updated_by: str | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def _validate_targets(self) -> "RoutingConfig":
        if self.active_inventory == self.standby_inventory:
            raise ValueError(
                "active_inventory and standby_inventory must refer to distinct targets"
            )
        return self


class DependencyPath(BaseModel):
    """Request-flow dependency path from an impacted caller to the failed service."""

    model_config = ConfigDict(extra="forbid")

    nodes: list[str]
    relationships: list[EdgeRelationship]


class BlastRadiusResult(BaseModel):
    """Structured routing-aware blast-radius output for Policy Engine and Incident API."""

    model_config = ConfigDict(extra="forbid")

    failed_service: str
    is_known_service: bool
    is_active_path: bool
    is_standby_target: bool
    standby_redundancy_lost: bool
    impact_scope: ImpactScope
    active_inventory: str | None = None
    standby_inventory: str | None = None
    routing_version: int | None = None
    affected_services: list[str] = Field(default_factory=list)
    direct_dependents: list[str] = Field(default_factory=list)
    indirect_dependents: list[str] = Field(default_factory=list)
    dependency_paths: list[DependencyPath] = Field(default_factory=list)
    async_decoupled_services: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class DependencyGraphSnapshot(BaseModel):
    """Serializable topology snapshot matching GET /api/v1/dependency-graph."""

    model_config = ConfigDict(extra="forbid")

    nodes: list[ServiceNode]
    edges: list[DependencyEdge]
