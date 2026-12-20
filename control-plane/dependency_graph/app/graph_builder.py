"""Static dependency graph construction, loading, and validation using NetworkX."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import networkx as nx
from pydantic import ValidationError
import yaml

from app.exceptions import GraphValidationError
from app.models import DependencyEdge, DependencyGraphSpec, ServiceNode

SYNCHRONOUS_RELATIONSHIPS = frozenset({"depends_on", "routes_to"})
ASYNC_RELATIONSHIPS = frozenset({"publishes_to", "consumes_from"})


def get_default_topology_spec() -> DependencyGraphSpec:
    """Return the canonical static dependency graph for the AutoRecover workload."""
    nodes = [
        ServiceNode(
            id="order-service",
            name="Order Service",
            type="workload",
            health="unknown",
            metadata={"role": "checkout-orchestrator", "runtime": "aws-lambda"},
        ),
        ServiceNode(
            id="inventory-router",
            name="Inventory Router",
            type="workload",
            health="unknown",
            metadata={"role": "dynamic-router", "runtime": "aws-lambda"},
        ),
        ServiceNode(
            id="inventory-a",
            name="Inventory A",
            type="workload",
            health="unknown",
            metadata={"role": "primary", "runtime": "aws-lambda"},
        ),
        ServiceNode(
            id="inventory-b",
            name="Inventory B",
            type="workload",
            health="unknown",
            metadata={"role": "standby", "runtime": "aws-lambda"},
        ),
        ServiceNode(
            id="payment-queue",
            name="Payment Queue",
            type="infrastructure",
            health="unknown",
            metadata={"role": "async-queue", "service": "aws-sqs"},
        ),
        ServiceNode(
            id="payment-service",
            name="Payment Service",
            type="workload",
            health="unknown",
            metadata={"role": "async-worker", "runtime": "aws-lambda"},
        ),
    ]

    edges = [
        DependencyEdge(
            source="order-service",
            target="inventory-router",
            relationship="depends_on",
        ),
        DependencyEdge(
            source="inventory-router",
            target="inventory-a",
            relationship="routes_to",
        ),
        DependencyEdge(
            source="inventory-router",
            target="inventory-b",
            relationship="routes_to",
        ),
        DependencyEdge(
            source="order-service",
            target="payment-queue",
            relationship="publishes_to",
        ),
        DependencyEdge(
            source="payment-service",
            target="payment-queue",
            relationship="consumes_from",
        ),
    ]

    return DependencyGraphSpec(nodes=nodes, edges=edges)


def load_topology_spec_from_dict(payload: dict[str, Any]) -> DependencyGraphSpec:
    """Validate and parse a dependency graph specification dictionary."""
    try:
        return DependencyGraphSpec.model_validate(payload)
    except ValidationError as exc:
        raise GraphValidationError(f"Invalid dependency graph specification: {exc}") from exc


def load_topology_spec_from_file(config_path: str | Path) -> DependencyGraphSpec:
    """Load and validate a dependency graph specification from JSON or YAML."""
    path = Path(config_path)
    if not path.is_file():
        raise GraphValidationError(f"Dependency graph configuration file not found: {path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
        suffix = path.suffix.lower()
        if suffix == ".json":
            parsed = json.loads(raw_text)
        elif suffix in {".yaml", ".yml"}:
            parsed = yaml.safe_load(raw_text)
        else:
            raise GraphValidationError(
                f"Unsupported graph configuration format '{path.suffix}'; use .json, .yaml, or .yml"
            )
    except (OSError, json.JSONDecodeError, yaml.YAMLError) as exc:
        raise GraphValidationError(
            f"Failed to read dependency graph configuration '{path}': {exc}"
        ) from exc

    if not isinstance(parsed, dict):
        raise GraphValidationError("Dependency graph configuration must decode to a JSON/YAML object")

    return load_topology_spec_from_dict(parsed)


def build_dependency_graph(spec: DependencyGraphSpec) -> nx.DiGraph:
    """Construct and validate a NetworkX DiGraph using caller -> target edge direction."""
    if not isinstance(spec, DependencyGraphSpec):
        spec = load_topology_spec_from_dict(spec)

    graph = nx.DiGraph()
    for node in spec.nodes:
        graph.add_node(
            node.id,
            name=node.name,
            type=node.type,
            health=node.health,
            observed_at=node.observed_at,
            metadata=dict(node.metadata),
        )

    for edge in spec.edges:
        # Guard against multi-relationship edges between the same (source, target) pair on DiGraph.
        if graph.has_edge(edge.source, edge.target):
            raise GraphValidationError(
                f"Conflicting edges between '{edge.source}' and '{edge.target}'"
            )
        graph.add_edge(
            edge.source,
            edge.target,
            relationship=edge.relationship,
            metadata=dict(edge.metadata),
        )

    sync_edges = [
        (u, v)
        for u, v, data in graph.edges(data=True)
        if data.get("relationship") in SYNCHRONOUS_RELATIONSHIPS
    ]
    sync_subgraph = graph.edge_subgraph(sync_edges)
    if not nx.is_directed_acyclic_graph(sync_subgraph):
        raise GraphValidationError(
            "Synchronous dependency graph must be acyclic (contains a dependency cycle)"
        )

    return graph


def initialize_dependency_graph(
    config_path: str | Path | None = None,
) -> tuple[DependencyGraphSpec, nx.DiGraph]:
    """Statically initialize and validate the dependency graph specification and DiGraph."""
    spec = (
        load_topology_spec_from_file(config_path)
        if config_path is not None
        else get_default_topology_spec()
    )
    graph = build_dependency_graph(spec)
    return spec, graph


def init_fastapi_dependency_graph(
    app: Any,
    config_path: str | Path | None = None,
) -> nx.DiGraph:
    """Initialize and attach the static dependency graph onto a FastAPI app.state."""
    spec, graph = initialize_dependency_graph(config_path=config_path)
    app.state.dependency_graph_spec = spec
    app.state.dependency_graph = graph
    return graph
