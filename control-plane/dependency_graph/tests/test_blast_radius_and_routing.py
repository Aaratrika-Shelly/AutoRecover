"""Tests for routing-state-aware blast-radius analysis and DynamoDB reads."""

from unittest.mock import MagicMock

from botocore.exceptions import ClientError
import pytest

from app.analyzer import DependencyGraphService, build_effective_graph
from app.config import DependencyGraphSettings
from app.exceptions import RoutingConfigNotFoundError, RoutingConfigReadError
from app.graph_builder import initialize_dependency_graph, load_topology_spec_from_dict
from app.models import RoutingConfig
from app.repository import RoutingConfigRepository
from tests.conftest import seed_routing_config


def test_active_inventory_a_failure_blast_radius(dynamodb_resource) -> None:
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
        version=1,
    )
    service = DependencyGraphService.create(dynamodb_resource=dynamodb_resource)

    result = service.analyze_blast_radius("inventory-a")

    assert result.is_known_service is True
    assert result.is_active_path is True
    assert result.is_standby_target is False
    assert result.standby_redundancy_lost is False
    assert result.impact_scope == "ACTIVE_PATH"
    assert result.active_inventory == "inventory-a"
    assert result.standby_inventory == "inventory-b"
    assert result.routing_version == 1
    assert result.affected_services == ["inventory-router", "order-service"]
    assert result.direct_dependents == ["inventory-router"]
    assert result.indirect_dependents == ["order-service"]
    assert [(p.nodes, p.relationships) for p in result.dependency_paths] == [
        (["inventory-router", "inventory-a"], ["routes_to"]),
        (["order-service", "inventory-router", "inventory-a"], ["depends_on", "routes_to"]),
    ]


def test_standby_inventory_b_failure_is_isolated_from_active_path(
    dynamodb_resource,
) -> None:
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
        version=1,
    )
    service = DependencyGraphService.create(dynamodb_resource=dynamodb_resource)

    result = service.analyze_blast_radius("inventory-b")

    assert result.is_known_service is True
    assert result.is_active_path is False
    assert result.is_standby_target is True
    assert result.standby_redundancy_lost is True
    assert result.impact_scope == "STANDBY_CAPACITY"
    assert result.affected_services == []
    assert result.direct_dependents == []
    assert result.indirect_dependents == []
    assert result.dependency_paths == []


def test_failover_to_inventory_b_updates_blast_radius_dynamically(
    dynamodb_resource,
) -> None:
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-a",
        standby_inventory="inventory-b",
        version=1,
    )
    service = DependencyGraphService.create(dynamodb_resource=dynamodb_resource)

    # Simulate Recovery Worker switching active routing target to inventory-b.
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-b",
        standby_inventory="inventory-a",
        version=2,
    )

    result_b = service.analyze_blast_radius("inventory-b")
    assert result_b.is_active_path is True
    assert result_b.is_standby_target is False
    assert result_b.impact_scope == "ACTIVE_PATH"
    assert result_b.routing_version == 2
    assert result_b.affected_services == ["inventory-router", "order-service"]

    result_a = service.analyze_blast_radius("inventory-a")
    assert result_a.is_active_path is False
    assert result_a.is_standby_target is True
    assert result_a.standby_redundancy_lost is True
    assert result_a.impact_scope == "STANDBY_CAPACITY"
    assert result_a.affected_services == []


def test_router_order_payment_and_queue_failure_scenarios(dynamodb_resource) -> None:
    seed_routing_config(dynamodb_resource, active_inventory="inventory-a", version=1)
    service = DependencyGraphService.create(dynamodb_resource=dynamodb_resource)

    router_result = service.analyze_blast_radius("inventory-router")
    assert router_result.impact_scope == "ACTIVE_PATH"
    assert router_result.is_active_path is True
    assert router_result.affected_services == ["order-service"]
    assert router_result.direct_dependents == ["order-service"]
    assert router_result.indirect_dependents == []

    order_result = service.analyze_blast_radius("order-service")
    assert order_result.impact_scope == "NO_UPSTREAM_DEPENDENTS"
    assert order_result.is_active_path is True
    assert order_result.affected_services == []

    payment_result = service.analyze_blast_radius("payment-service")
    assert payment_result.impact_scope == "DECOUPLED_ASYNC"
    assert payment_result.is_active_path is False
    assert payment_result.affected_services == []

    queue_result = service.analyze_blast_radius("payment-queue")
    assert queue_result.impact_scope == "DECOUPLED_ASYNC"
    assert queue_result.is_active_path is False
    assert queue_result.affected_services == []
    assert queue_result.async_decoupled_services == ["order-service", "payment-service"]


def test_unknown_service_and_disconnected_component_handling(dynamodb_resource) -> None:
    seed_routing_config(dynamodb_resource, active_inventory="inventory-a", version=1)
    service = DependencyGraphService.create(dynamodb_resource=dynamodb_resource)

    unknown = service.analyze_blast_radius("nonexistent-service")
    assert unknown.is_known_service is False
    assert unknown.is_active_path is False
    assert unknown.impact_scope == "UNKNOWN_SERVICE"
    assert unknown.affected_services == []
    assert unknown.warnings

    custom_spec = load_topology_spec_from_dict(
        {
            "nodes": [
                {"id": "order-service", "name": "Order Service"},
                {"id": "inventory-router", "name": "Inventory Router"},
                {"id": "inventory-a", "name": "Inventory A"},
                {"id": "inventory-b", "name": "Inventory B"},
                {"id": "isolated-analytics", "name": "Isolated Analytics"},
            ],
            "edges": [
                {
                    "source": "order-service",
                    "target": "inventory-router",
                    "relationship": "depends_on",
                },
                {
                    "source": "inventory-router",
                    "target": "inventory-a",
                    "relationship": "routes_to",
                },
                {
                    "source": "inventory-router",
                    "target": "inventory-b",
                    "relationship": "routes_to",
                },
            ],
        }
    )
    from app.analyzer import BlastRadiusAnalyzer
    from app.graph_builder import build_dependency_graph

    analyzer = BlastRadiusAnalyzer(build_dependency_graph(custom_spec))
    routing = RoutingConfig(active_inventory="inventory-a", standby_inventory="inventory-b")

    isolated = analyzer.analyze("isolated-analytics", routing_config=routing)
    assert isolated.is_known_service is True
    assert isolated.is_active_path is False
    assert isolated.impact_scope == "NO_UPSTREAM_DEPENDENTS"
    assert isolated.affected_services == []

    active = analyzer.analyze("inventory-a", routing_config=routing)
    assert "isolated-analytics" not in active.affected_services


def test_effective_graph_and_snapshot_contract(dynamodb_resource) -> None:
    seed_routing_config(
        dynamodb_resource,
        active_inventory="inventory-b",
        standby_inventory="inventory-a",
        version=3,
    )
    service = DependencyGraphService.create(dynamodb_resource=dynamodb_resource)

    snapshot = service.get_effective_snapshot(
        service_health={"inventory-a": "unhealthy", "inventory-b": "healthy"}
    )
    edge_pairs = {(e.source, e.target, e.relationship) for e in snapshot.edges}
    assert ("inventory-router", "inventory-b", "routes_to") in edge_pairs
    assert ("inventory-router", "inventory-a", "routes_to") not in edge_pairs

    nodes_by_id = {n.id: n for n in snapshot.nodes}
    assert nodes_by_id["inventory-a"].health == "unhealthy"
    assert nodes_by_id["inventory-b"].health == "healthy"

    _, base_graph = initialize_dependency_graph()
    routing = RoutingConfig(active_inventory="inventory-a", standby_inventory="inventory-b")
    eff_sync = build_effective_graph(base_graph, routing, include_async=False)
    assert eff_sync.has_edge("inventory-router", "inventory-a")
    assert not eff_sync.has_edge("inventory-router", "inventory-b")
    assert not eff_sync.has_edge("order-service", "payment-queue")


def test_routing_repository_uses_consistent_read_and_handles_errors(
    dynamodb_resource,
) -> None:
    repo = RoutingConfigRepository(dynamodb_resource=dynamodb_resource)
    with pytest.raises(RoutingConfigNotFoundError):
        repo.get_routing_config()

    mock_table = MagicMock()
    mock_table.get_item.return_value = {
        "Item": {
            "config_id": "inventory-routing",
            "active_inventory": "inventory-a",
            "standby_inventory": "inventory-b",
            "version": 1,
        }
    }
    mock_resource = MagicMock()
    mock_resource.Table.return_value = mock_table

    spy_repo = RoutingConfigRepository(
        dynamodb_resource=mock_resource,
        settings=DependencyGraphSettings(),
    )
    cfg = spy_repo.get_routing_config()
    assert cfg.active_inventory == "inventory-a"
    mock_table.get_item.assert_called_once_with(
        Key={"config_id": "inventory-routing"},
        ConsistentRead=True,
    )

    mock_table.get_item.side_effect = ClientError(
        {"Error": {"Code": "InternalServerError", "Message": "ddb error"}},
        "GetItem",
    )
    with pytest.raises(RoutingConfigReadError):
        spy_repo.get_routing_config()

    mock_table.get_item.side_effect = None
    mock_table.get_item.return_value = {"Item": {"config_id": "inventory-routing"}}
    with pytest.raises(RoutingConfigReadError):
        spy_repo.get_routing_config()
