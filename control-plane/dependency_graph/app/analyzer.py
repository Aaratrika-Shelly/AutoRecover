"""Routing-state-aware dependency graph and blast-radius analysis."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import networkx as nx

from app.config import DependencyGraphSettings
from app.graph_builder import (
    ASYNC_RELATIONSHIPS,
    SYNCHRONOUS_RELATIONSHIPS,
    initialize_dependency_graph,
)
from app.models import (
    BlastRadiusResult,
    DependencyEdge,
    DependencyGraphSnapshot,
    DependencyGraphSpec,
    DependencyPath,
    EdgeRelationship,
    HealthStatus,
    ImpactScope,
    RoutingConfig,
    ServiceNode,
)
from app.repository import RoutingConfigRepository

logger = logging.getLogger("autorecover.dependency_graph")


def _log_event(level: int, event: str, **fields: Any) -> None:
    payload = {"component": "dependency_graph", "event": event, **fields}
    logger.log(level, json.dumps(payload, default=str))


def build_effective_graph(
    base_graph: nx.DiGraph,
    routing_config: RoutingConfig,
    *,
    include_async: bool = True,
) -> nx.DiGraph:
    """Derive an effective DiGraph reflecting the active inventory routing target.

    Excludes inactive ``routes_to`` edges so standby inventory targets are not
    treated as active synchronous request-path dependencies.
    """
    effective = nx.DiGraph()
    for node_id, attrs in base_graph.nodes(data=True):
        effective.add_node(node_id, **attrs)

    allowed_relationships = set(SYNCHRONOUS_RELATIONSHIPS)
    if include_async:
        allowed_relationships.update(ASYNC_RELATIONSHIPS)

    for source, target, attrs in base_graph.edges(data=True):
        relationship = attrs.get("relationship")
        if relationship not in allowed_relationships:
            continue
        if relationship == "routes_to" and target != routing_config.active_inventory:
            continue
        effective.add_edge(source, target, **attrs)

    return effective


class BlastRadiusAnalyzer:
    """Performs reverse-traversal blast-radius analysis using NetworkX."""

    def __init__(
        self,
        base_graph: nx.DiGraph,
        routing_repository: RoutingConfigRepository | None = None,
    ) -> None:
        self.base_graph = base_graph
        self.routing_repository = routing_repository

    def _resolve_routing_config(
        self,
        routing_config: RoutingConfig | None,
    ) -> RoutingConfig:
        if routing_config is not None:
            return routing_config
        if self.routing_repository is None:
            raise ValueError(
                "Either routing_config or routing_repository must be provided."
            )
        return self.routing_repository.get_routing_config()

    def _is_standby_only_target(
        self,
        service_id: str,
        effective_sync_graph: nx.DiGraph,
        routing_config: RoutingConfig,
    ) -> bool:
        effective_preds = list(effective_sync_graph.predecessors(service_id))
        if effective_preds:
            return False
        if service_id == routing_config.standby_inventory:
            return True
        base_routes_to_preds = [
            u
            for u, _, data in self.base_graph.in_edges(service_id, data=True)
            if data.get("relationship") == "routes_to"
        ]
        return bool(base_routes_to_preds)

    def _is_on_active_sync_path(
        self,
        service_id: str,
        effective_sync_graph: nx.DiGraph,
        affected_services: list[str],
    ) -> bool:
        if affected_services:
            return True
        return any(
            data.get("relationship") in SYNCHRONOUS_RELATIONSHIPS
            for _, _, data in effective_sync_graph.out_edges(service_id, data=True)
        )

    def _build_dependency_paths(
        self,
        effective_sync_graph: nx.DiGraph,
        affected_services: list[str],
        failed_service: str,
    ) -> list[DependencyPath]:
        paths: list[DependencyPath] = []
        for caller in affected_services:
            node_path = nx.shortest_path(
                effective_sync_graph,
                source=caller,
                target=failed_service,
            )
            relationships: list[EdgeRelationship] = [
                effective_sync_graph.edges[node_path[idx], node_path[idx + 1]][
                    "relationship"
                ]
                for idx in range(len(node_path) - 1)
            ]
            paths.append(DependencyPath(nodes=node_path, relationships=relationships))
        return paths

    def analyze(
        self,
        failed_service: str,
        routing_config: RoutingConfig | None = None,
    ) -> BlastRadiusResult:
        """Analyze upstream blast radius for ``failed_service`` under current routing."""
        resolved_routing = self._resolve_routing_config(routing_config)

        if failed_service not in self.base_graph:
            warning = (
                f"Unknown service '{failed_service}' is not registered in the dependency graph."
            )
            _log_event(
                logging.WARNING,
                "unknown_service_analyzed",
                failed_service=failed_service,
                active_inventory=resolved_routing.active_inventory,
            )
            return BlastRadiusResult(
                failed_service=failed_service,
                is_known_service=False,
                is_active_path=False,
                is_standby_target=False,
                standby_redundancy_lost=False,
                impact_scope="UNKNOWN_SERVICE",
                active_inventory=resolved_routing.active_inventory,
                standby_inventory=resolved_routing.standby_inventory,
                routing_version=resolved_routing.version,
                warnings=[warning],
            )

        effective_sync = build_effective_graph(
            self.base_graph,
            resolved_routing,
            include_async=False,
        )
        effective_full = build_effective_graph(
            self.base_graph,
            resolved_routing,
            include_async=True,
        )

        is_standby = self._is_standby_only_target(
            failed_service,
            effective_sync,
            resolved_routing,
        )

        # Reverse traversal using NetworkX ancestors() without mutating edge direction.
        sync_ancestors = nx.ancestors(effective_sync, failed_service)
        shortest_distances = {
            caller: nx.shortest_path_length(
                effective_sync, source=caller, target=failed_service
            )
            for caller in sync_ancestors
        }
        affected_services = sorted(
            sync_ancestors,
            key=lambda service: (shortest_distances[service], service),
        )

        direct_dependents = sorted(effective_sync.predecessors(failed_service))
        direct_set = set(direct_dependents)
        indirect_dependents = [
            svc for svc in affected_services if svc not in direct_set
        ]
        dependency_paths = self._build_dependency_paths(
            effective_sync,
            affected_services,
            failed_service,
        )

        full_ancestors = nx.ancestors(effective_full, failed_service)
        async_decoupled_services = sorted(full_ancestors - sync_ancestors)

        is_active_path = (not is_standby) and self._is_on_active_sync_path(
            failed_service,
            effective_sync,
            affected_services,
        )

        has_async_edges = any(
            data.get("relationship") in ASYNC_RELATIONSHIPS
            for _, _, data in self.base_graph.edges(failed_service, data=True)
        ) or any(
            data.get("relationship") in ASYNC_RELATIONSHIPS
            for _, _, data in self.base_graph.in_edges(failed_service, data=True)
        )

        impact_scope: ImpactScope
        if is_standby:
            impact_scope = "STANDBY_CAPACITY"
        elif affected_services:
            impact_scope = "ACTIVE_PATH"
        elif not is_active_path and (has_async_edges or async_decoupled_services):
            impact_scope = "DECOUPLED_ASYNC"
        else:
            impact_scope = "NO_UPSTREAM_DEPENDENTS"

        result = BlastRadiusResult(
            failed_service=failed_service,
            is_known_service=True,
            is_active_path=is_active_path,
            is_standby_target=is_standby,
            standby_redundancy_lost=is_standby,
            impact_scope=impact_scope,
            active_inventory=resolved_routing.active_inventory,
            standby_inventory=resolved_routing.standby_inventory,
            routing_version=resolved_routing.version,
            affected_services=affected_services,
            direct_dependents=direct_dependents,
            indirect_dependents=indirect_dependents,
            dependency_paths=dependency_paths,
            async_decoupled_services=async_decoupled_services,
        )

        _log_event(
            logging.INFO,
            "blast_radius_analyzed",
            failed_service=failed_service,
            impact_scope=impact_scope,
            is_active_path=is_active_path,
            standby_redundancy_lost=is_standby,
            active_inventory=resolved_routing.active_inventory,
            affected_services=affected_services,
        )
        return result


class DependencyGraphService:
    """High-level facade combining static graph initialization, routing reads, and analysis."""

    def __init__(
        self,
        spec: DependencyGraphSpec,
        base_graph: nx.DiGraph,
        routing_repository: RoutingConfigRepository | None = None,
    ) -> None:
        self.spec = spec
        self.base_graph = base_graph
        self.routing_repository = routing_repository
        self.analyzer = BlastRadiusAnalyzer(
            base_graph=base_graph,
            routing_repository=routing_repository,
        )

    @classmethod
    def create(
        cls,
        *,
        config_path: str | Path | None = None,
        dynamodb_resource: Any | None = None,
        settings: DependencyGraphSettings | None = None,
    ) -> "DependencyGraphService":
        """Initialize the static graph and routing repository."""
        spec, graph = initialize_dependency_graph(config_path=config_path)
        repository = RoutingConfigRepository(
            dynamodb_resource=dynamodb_resource,
            settings=settings,
        )
        return cls(spec=spec, base_graph=graph, routing_repository=repository)

    def analyze_blast_radius(
        self,
        failed_service: str,
        routing_config: RoutingConfig | None = None,
    ) -> BlastRadiusResult:
        """Analyze the blast radius of a failure in ``failed_service``."""
        return self.analyzer.analyze(
            failed_service=failed_service,
            routing_config=routing_config,
        )

    def get_effective_snapshot(
        self,
        routing_config: RoutingConfig | None = None,
        service_health: dict[str, HealthStatus] | None = None,
        *,
        include_async: bool = True,
    ) -> DependencyGraphSnapshot:
        """Return a serializable snapshot of nodes and active edges for API consumers."""
        resolved_routing = (
            routing_config
            if routing_config is not None
            else (
                self.routing_repository.get_routing_config()
                if self.routing_repository is not None
                else None
            )
        )
        graph = (
            build_effective_graph(
                self.base_graph,
                resolved_routing,
                include_async=include_async,
            )
            if resolved_routing is not None
            else self.base_graph
        )
        health_map = service_health or {}

        nodes = [
            ServiceNode(
                id=node_id,
                name=attrs["name"],
                type=attrs["type"],
                health=health_map.get(node_id, attrs.get("health", "unknown")),
                observed_at=attrs.get("observed_at"),
                metadata=dict(attrs.get("metadata", {})),
            )
            for node_id, attrs in graph.nodes(data=True)
        ]
        edges = [
            DependencyEdge(
                source=source,
                target=target,
                relationship=attrs["relationship"],
                metadata=dict(attrs.get("metadata", {})),
            )
            for source, target, attrs in graph.edges(data=True)
        ]
        return DependencyGraphSnapshot(nodes=nodes, edges=edges)
