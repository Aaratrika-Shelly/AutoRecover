"""Tests for static dependency graph construction, loading, and validation."""

from pathlib import Path
from types import SimpleNamespace
import json

import networkx as nx
import pytest

from app.exceptions import GraphValidationError
from app.graph_builder import (
    build_dependency_graph,
    get_default_topology_spec,
    init_fastapi_dependency_graph,
    initialize_dependency_graph,
    load_topology_spec_from_dict,
    load_topology_spec_from_file,
)


def test_default_topology_spec_and_graph_direction() -> None:
    spec, graph = initialize_dependency_graph()

    assert isinstance(graph, nx.DiGraph)
    assert {node.id for node in spec.nodes} == {
        "order-service",
        "inventory-router",
        "inventory-a",
        "inventory-b",
        "payment-queue",
        "payment-service",
    }
    assert graph.edges["order-service", "inventory-router"]["relationship"] == "depends_on"
    assert graph.edges["inventory-router", "inventory-a"]["relationship"] == "routes_to"
    assert graph.edges["inventory-router", "inventory-b"]["relationship"] == "routes_to"
    assert graph.edges["order-service", "payment-queue"]["relationship"] == "publishes_to"
    assert graph.edges["payment-service", "payment-queue"]["relationship"] == "consumes_from"


def test_load_topology_from_json_and_yaml(tmp_path: Path) -> None:
    payload = {
        "nodes": [
            {"id": "svc-a", "name": "Service A", "type": "workload"},
            {"id": "svc-b", "name": "Service B", "type": "workload"},
        ],
        "edges": [
            {"source": "svc-a", "target": "svc-b", "relationship": "depends_on"}
        ],
    }

    json_file = tmp_path / "topology.json"
    json_file.write_text(json.dumps(payload), encoding="utf-8")
    spec_json, graph_json = initialize_dependency_graph(config_path=json_file)
    assert len(spec_json.nodes) == 2
    assert graph_json.has_edge("svc-a", "svc-b")

    yaml_file = tmp_path / "topology.yaml"
    yaml_file.write_text(
        """
nodes:
  - id: svc-a
    name: Service A
    type: workload
  - id: svc-b
    name: Service B
    type: workload
edges:
  - source: svc-a
    target: svc-b
    relationship: depends_on
""".strip(),
        encoding="utf-8",
    )
    spec_yaml = load_topology_spec_from_file(yaml_file)
    assert len(spec_yaml.edges) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {
            "nodes": [
                {"id": "svc-a", "name": "A1"},
                {"id": "svc-a", "name": "A2"},
            ],
            "edges": [],
        },
        {
            "nodes": [{"id": "svc-a", "name": "A"}],
            "edges": [
                {"source": "svc-a", "target": "svc-a", "relationship": "depends_on"}
            ],
        },
        {
            "nodes": [{"id": "svc-a", "name": "A"}],
            "edges": [
                {"source": "svc-a", "target": "missing", "relationship": "depends_on"}
            ],
        },
        {
            "nodes": [
                {"id": "svc-a", "name": "A"},
                {"id": "svc-b", "name": "B"},
            ],
            "edges": [
                {"source": "svc-a", "target": "svc-b", "relationship": "depends_on"},
                {"source": "svc-a", "target": "svc-b", "relationship": "depends_on"},
            ],
        },
    ],
)
def test_invalid_topology_specs_raise_validation_error(payload: dict) -> None:
    with pytest.raises(GraphValidationError):
        load_topology_spec_from_dict(payload)


def test_conflicting_edge_relationships_and_cycles_rejected() -> None:
    spec_conflict = load_topology_spec_from_dict(
        {
            "nodes": [
                {"id": "svc-a", "name": "A"},
                {"id": "svc-b", "name": "B"},
            ],
            "edges": [
                {"source": "svc-a", "target": "svc-b", "relationship": "depends_on"},
                {"source": "svc-a", "target": "svc-b", "relationship": "routes_to"},
            ],
        }
    )
    with pytest.raises(GraphValidationError, match="Conflicting edges"):
        build_dependency_graph(spec_conflict)

    spec_cycle = load_topology_spec_from_dict(
        {
            "nodes": [
                {"id": "svc-a", "name": "A"},
                {"id": "svc-b", "name": "B"},
            ],
            "edges": [
                {"source": "svc-a", "target": "svc-b", "relationship": "depends_on"},
                {"source": "svc-b", "target": "svc-a", "relationship": "depends_on"},
            ],
        }
    )
    with pytest.raises(GraphValidationError, match="acyclic"):
        build_dependency_graph(spec_cycle)


def test_invalid_config_file_paths_raise_validation_error(tmp_path: Path) -> None:
    with pytest.raises(GraphValidationError, match="not found"):
        load_topology_spec_from_file(tmp_path / "does-not-exist.json")

    bad_ext = tmp_path / "topology.txt"
    bad_ext.write_text("{}", encoding="utf-8")
    with pytest.raises(GraphValidationError, match="Unsupported graph configuration format"):
        load_topology_spec_from_file(bad_ext)


def test_init_fastapi_dependency_graph_attaches_state() -> None:
    dummy_app = SimpleNamespace(state=SimpleNamespace())
    graph = init_fastapi_dependency_graph(dummy_app)

    assert isinstance(graph, nx.DiGraph)
    assert dummy_app.state.dependency_graph is graph
    assert len(dummy_app.state.dependency_graph_spec.nodes) == len(
        get_default_topology_spec().nodes
    )
