
import pytest
from unittest.mock import MagicMock

from app.router import DynamicInventoryRouter
from app.exceptions import (
    InvalidInventoryTargetError,
    CircuitBreakerOpenError,
    RoutingConfigNotFoundError,
    InventoryInvocationError
)


def make_config(active="inventory-b", state="CLOSED"):
    config = MagicMock()
    config.active_inventory = active
    config.targets = {
        active: MagicMock(circuit_breaker_state=state)
    }
    return config


def test_routes_to_active_inventory():
    repository = MagicMock()
    repository.get_routing_config.return_value = make_config()

    lambda_client = MagicMock()
    lambda_client.invoke.return_value = {
        "Payload": MagicMock(
            read=lambda: b'{"status_code": 200, "body": {"status": "RESERVED"}}'
        )
    }

    router = DynamicInventoryRouter(repository, lambda_client)

    result = router.route_request({"operation": "reserve"})

    assert result["status_code"] == 200
    assert lambda_client.invoke.call_args.kwargs["FunctionName"] == (
        "autorecover-inventory-b"
    )


def test_rejects_invalid_target():
    repository = MagicMock()
    repository.get_routing_config.return_value = make_config(
        active="inventory-c"
    )

    router = DynamicInventoryRouter(repository, MagicMock())

    with pytest.raises(InvalidInventoryTargetError):
        router.route_request({"operation": "reserve"})


def test_rejects_open_circuit():
    repository = MagicMock()
    repository.get_routing_config.return_value = make_config(
        active="inventory-a",
        state="OPEN"
    )

    router = DynamicInventoryRouter(repository, MagicMock())

    with pytest.raises(CircuitBreakerOpenError):
        router.route_request({"operation": "reserve"})


def test_missing_config_is_propagated():
    repository = MagicMock()
    repository.get_routing_config.side_effect = (
        RoutingConfigNotFoundError("Configuration missing")
    )

    router = DynamicInventoryRouter(repository, MagicMock())

    with pytest.raises(RoutingConfigNotFoundError):
        router.route_request({"operation": "reserve"})


def test_lambda_failure_is_handled():
    repository = MagicMock()
    repository.get_routing_config.return_value = make_config()

    lambda_client = MagicMock()
    lambda_client.invoke.side_effect = Exception("Simulated failure")

    router = DynamicInventoryRouter(repository, lambda_client)

    with pytest.raises(InventoryInvocationError):
        router.route_request({"operation": "reserve"})
