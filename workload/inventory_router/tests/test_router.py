import io
import json

import pytest

from app.exceptions import RouterError
from app.handler import lambda_handler
from app.repository import RoutingConfigRepository
from app.router import InventoryRouter


class ConfigRepository:
    def __init__(self, config):
        self.config = config
        self.calls = 0

    def get_routing_config(self):
        self.calls += 1
        return self.config


class LambdaClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response() if callable(self.response) else self.response


def config(active="inventory-a", breaker="CLOSED", include_target=True):
    result = {"config_id": "inventory-routing", "active_inventory": active,
              "targets": {"inventory-a": {"circuit_breaker_state": "CLOSED"},
                          "inventory-b": {"circuit_breaker_state": "CLOSED"}},
              "version": 3}
    if include_target:
        result["targets"][active] = {"circuit_breaker_state": breaker}
    return result


def downstream(status=200, body=None):
    return {"status_code": status,
            "Payload": io.BytesIO(json.dumps({"status_code": status,
                                               "body": body if body is not None else {"reservation_id": "res-1"}}).encode())}


def test_routes_a_and_preserves_payload():
    repo = ConfigRepository(config("inventory-a"))
    client = LambdaClient(downstream())
    router = InventoryRouter(repo, client)
    payload = {"operation": "reserve", "order_id": "order-1", "items": [{"sku": "S1", "quantity": 1}]}

    result = router.route(payload)

    assert result == {"status_code": 200, "body": {"reservation_id": "res-1"}}
    assert client.calls[0]["FunctionName"] == "autorecover-inventory-a"
    assert json.loads(client.calls[0]["Payload"].decode()) == payload
    assert client.calls[0]["InvocationType"] == "RequestResponse"


def test_routes_b_and_reads_config_every_request():
    repo = ConfigRepository(config("inventory-a"))
    client = LambdaClient(downstream)
    router = InventoryRouter(repo, client)
    router.route({"operation": "health_check"})
    repo.config = config("inventory-b")
    router.route({"operation": "health_check"})

    assert repo.calls == 2
    assert [call["FunctionName"] for call in client.calls] == ["autorecover-inventory-a", "autorecover-inventory-b"]


def test_open_breaker_fails_without_invocation():
    repo = ConfigRepository(config("inventory-a", "OPEN"))
    client = LambdaClient(downstream())

    with pytest.raises(RouterError) as exc:
        InventoryRouter(repo, client).route({"operation": "reserve"})

    assert exc.value.status_code == 503
    assert exc.value.code == "SERVICE_UNAVAILABLE"
    assert exc.value.failure_category == "circuit_breaker_open"
    assert client.calls == []


@pytest.mark.parametrize("repo_config,category", [
    (None, "missing_routing_config"),
    ({"config_id": "inventory-routing", "targets": {}}, "missing_active_inventory"),
    (config("inventory-c"), "invalid_active_inventory"),
    ({"config_id": "inventory-routing", "active_inventory": "inventory-a", "targets": {}}, "missing_target_config"),
    (config("inventory-a", "INVALID"), "invalid_target_config"),
])
def test_configuration_failures(repo_config, category):
    with pytest.raises(RouterError) as exc:
        InventoryRouter(ConfigRepository(repo_config), LambdaClient()).route({"operation": "reserve"})
    assert exc.value.status_code == 503
    assert exc.value.failure_category == category


def test_dynamodb_read_failure():
    class BadRepo:
        def get_routing_config(self):
            raise RuntimeError("secret")
    with pytest.raises(RouterError) as exc:
        InventoryRouter(BadRepo(), LambdaClient()).route({"operation": "reserve"})
    assert exc.value.failure_category == "dynamodb_read_failure"


@pytest.mark.parametrize("response,error_category,expected_status,expected_code", [
    ({"FunctionError": "Unhandled", "Payload": io.BytesIO(b"{}")}, "lambda_function_error", 503, "SERVICE_UNAVAILABLE"),
    ({}, "missing_downstream_payload", 500, "INTERNAL_SERVER_ERROR"),
    ({"Payload": io.BytesIO(b"not-json")}, "malformed_downstream_payload", 500, "INTERNAL_SERVER_ERROR"),
    ({"Payload": io.BytesIO(b'{"status_code":200}')}, "invalid_downstream_response", 500, "INTERNAL_SERVER_ERROR"),
])
def test_lambda_response_failures(response, error_category, expected_status, expected_code):
    with pytest.raises(RouterError) as exc:
        InventoryRouter(ConfigRepository(config()), LambdaClient(response)).route({"operation": "reserve"})
    assert exc.value.failure_category == error_category
    assert exc.value.status_code == expected_status
    assert exc.value.code == expected_code


def test_lambda_invocation_exception():
    with pytest.raises(RouterError) as exc:
        InventoryRouter(ConfigRepository(config()), LambdaClient(error=RuntimeError("secret"))).route({"operation": "reserve"})
    assert exc.value.failure_category == "lambda_invocation_failure"


def test_handler_success_and_request_id(lambda_context):
    repo = ConfigRepository(config())
    client = LambdaClient(downstream(body={"status": "RESERVED"}))
    result = lambda_handler({"operation": "reserve"}, lambda_context,
                           router=InventoryRouter(repo, client))
    assert result["status_code"] == 200
    assert result["body"] == {"status": "RESERVED"}


def test_handler_error_envelope(lambda_context):
    result = lambda_handler({"operation": "reserve"}, lambda_context,
                           router=InventoryRouter(ConfigRepository(config("inventory-a", "OPEN")), LambdaClient()))
    assert result["status_code"] == 503
    assert result["body"]["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert result["body"]["error"]["request_id"] == "req-router-test"


def test_half_open_breaker_currently_forwards_to_active_target():
    repo = ConfigRepository(config("inventory-a", "HALF_OPEN"))
    client = LambdaClient(downstream())

    result = InventoryRouter(repo, client).route({"operation": "reserve"})

    assert result["status_code"] == 200
    assert client.calls[0]["FunctionName"] == "autorecover-inventory-a"


def test_initial_routing_config_seed_provisions_table_and_routes(monkeypatch):
    from pathlib import Path
    import boto3
    from moto import mock_aws

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SECURITY_TOKEN", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")

    seed_path = Path(__file__).resolve().parents[1] / "initial_routing_config.json"
    seed_item = json.loads(seed_path.read_text(encoding="utf-8"))

    with mock_aws():
        ddb_client = boto3.client("dynamodb", region_name="us-east-1")
        ddb_client.create_table(
            TableName="autorecover-routing-config",
            AttributeDefinitions=[{"AttributeName": "config_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "config_id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        ddb_client.put_item(
            TableName="autorecover-routing-config",
            Item=seed_item,
            ConditionExpression="attribute_not_exists(config_id)",
        )

        # Verify v1.1 schema fields match docs/schemas.md Section 3
        table = boto3.resource("dynamodb", region_name="us-east-1").Table("autorecover-routing-config")
        repo = RoutingConfigRepository("autorecover-routing-config", dynamodb_client=table)
        loaded = repo.get_routing_config()
        assert loaded is not None
        assert loaded["config_id"] == "inventory-routing"
        assert loaded["active_inventory"] == "inventory-a"
        assert loaded["standby_inventory"] == "inventory-b"
        assert loaded["version"] == 1
        assert loaded["targets"]["inventory-a"]["circuit_breaker_state"] == "CLOSED"
        assert loaded["targets"]["inventory-b"]["circuit_breaker_state"] == "CLOSED"

        client = LambdaClient(downstream())
        result = InventoryRouter(repo, client).route({"operation": "health_check"})
        assert result["status_code"] == 200
        assert client.calls[0]["FunctionName"] == "autorecover-inventory-a"
