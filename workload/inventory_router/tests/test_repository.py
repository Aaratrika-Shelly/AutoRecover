
import pytest
from unittest.mock import MagicMock

from app.repository import RoutingRepository
from app.exceptions import RoutingConfigNotFoundError


def sample_item():
    return {
        "config_id": "inventory-routing",
        "active_inventory": "inventory-b",
        "standby_inventory": "inventory-a",
        "targets": {
            "inventory-a": {
                "circuit_breaker_state": "OPEN",
                "failure_count": 5
            },
            "inventory-b": {
                "circuit_breaker_state": "CLOSED",
                "failure_count": 0
            }
        },
        "version": 2
    }


def test_repository_uses_consistent_read():

    mock_table = MagicMock()
    mock_table.get_item.return_value = {
        "Item": sample_item()
    }

    mock_dynamodb = MagicMock()
    mock_dynamodb.Table.return_value = mock_table

    repository = RoutingRepository(
        dynamodb_resource=mock_dynamodb
    )

    config = repository.get_routing_config()

    assert config.active_inventory == "inventory-b"
    assert config.version == 2

    mock_table.get_item.assert_called_once_with(
        Key={"config_id": "inventory-routing"},
        ConsistentRead=True
    )


def test_repository_handles_missing_config():

    mock_table = MagicMock()
    mock_table.get_item.return_value = {}

    mock_dynamodb = MagicMock()
    mock_dynamodb.Table.return_value = mock_table

    repository = RoutingRepository(
        dynamodb_resource=mock_dynamodb
    )

    with pytest.raises(RoutingConfigNotFoundError):
        repository.get_routing_config()
