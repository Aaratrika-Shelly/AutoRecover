"""SAM infrastructure validation tests for Payment Service deployment."""

from pathlib import Path
from typing import Any

import yaml


class _CloudFormationLoader(yaml.SafeLoader):
    """PyYAML SafeLoader supporting CloudFormation short-form intrinsic tags."""


def _construct_ref(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, Any]:
    return {"Ref": loader.construct_scalar(node)}


def _construct_getatt(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, Any]:
    if isinstance(node, yaml.ScalarNode):
        return {"Fn::GetAtt": loader.construct_scalar(node).split(".", 1)}
    return {"Fn::GetAtt": loader.construct_sequence(node)}


def _construct_fn(fn_name: str):
    def _constructor(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, Any]:
        if isinstance(node, yaml.ScalarNode):
            return {fn_name: loader.construct_scalar(node)}
        if isinstance(node, yaml.SequenceNode):
            return {fn_name: loader.construct_sequence(node)}
        return {fn_name: loader.construct_mapping(node)}

    return _constructor


_CloudFormationLoader.add_constructor("!Ref", _construct_ref)
_CloudFormationLoader.add_constructor("!GetAtt", _construct_getatt)
for _tag, _fn in [
    ("!Base64", "Fn::Base64"),
    ("!Cidr", "Fn::Cidr"),
    ("!FindInMap", "Fn::FindInMap"),
    ("!GetAZs", "Fn::GetAZs"),
    ("!ImportValue", "Fn::ImportValue"),
    ("!Join", "Fn::Join"),
    ("!Select", "Fn::Select"),
    ("!Split", "Fn::Split"),
    ("!Sub", "Fn::Sub"),
    ("!Transform", "Fn::Transform"),
    ("!And", "Fn::And"),
    ("!Equals", "Fn::Equals"),
    ("!If", "Fn::If"),
    ("!Not", "Fn::Not"),
    ("!Or", "Fn::Or"),
]:
    _CloudFormationLoader.add_constructor(_tag, _construct_fn(_fn))


def _load_template() -> dict[str, Any]:
    template_path = Path(__file__).resolve().parents[3] / "infrastructure" / "template.yaml"
    assert template_path.exists()
    raw = template_path.read_text(encoding="utf-8")
    return yaml.load(raw, Loader=_CloudFormationLoader)


def test_existing_resources_from_main_preserved() -> None:
    resources = _load_template()["Resources"]
    assert {
        "InventoryTable",
        "ReservationsTable",
        "OrdersTable",
        "IdempotencyTable",
        "InventoryServiceAFunction",
        "InventoryServiceBFunction",
        "RoutingConfigTable",
        "InventoryRouterFunction",
        "OrderServiceFunction",
    }.issubset(resources.keys())


def test_orders_and_idempotency_tables_configured_correctly() -> None:
    resources = _load_template()["Resources"]

    orders = resources["OrdersTable"]["Properties"]
    assert orders["TableName"] == "autorecover-orders"
    assert orders["BillingMode"] == "PAY_PER_REQUEST"
    assert orders["KeySchema"] == [{"AttributeName": "order_id", "KeyType": "HASH"}]

    idem = resources["PaymentIdempotencyTable"]["Properties"]
    assert idem["TableName"] == "autorecover-payment-idempotency"
    assert idem["BillingMode"] == "PAY_PER_REQUEST"
    assert idem["KeySchema"] == [{"AttributeName": "id", "KeyType": "HASH"}]
    assert idem["TimeToLiveSpecification"] == {
        "AttributeName": "expiration",
        "Enabled": True,
    }


def test_sqs_queue_visibility_timeout_and_dlq_configured() -> None:
    template = _load_template()
    resources = template["Resources"]
    fn_timeout = resources["PaymentServiceFunction"]["Properties"]["Timeout"]

    dlq = resources["PaymentDeadLetterQueue"]["Properties"]
    assert dlq["QueueName"] == "autorecover-payment-dlq"

    queue = resources["PaymentQueue"]["Properties"]
    assert queue["QueueName"] == "autorecover-payment-queue"
    assert queue["VisibilityTimeout"] >= 6 * fn_timeout
    assert queue["RedrivePolicy"]["maxReceiveCount"] >= 1
    assert queue["RedrivePolicy"]["deadLetterTargetArn"] == {
        "Fn::GetAtt": ["PaymentDeadLetterQueue", "Arn"]
    }


def test_payment_lambda_uses_sqs_partial_batch_and_least_privilege_iam() -> None:
    resources = _load_template()["Resources"]
    payment_resource = resources["PaymentServiceFunction"]
    assert "DependsOn" not in payment_resource

    fn = payment_resource["Properties"]
    assert fn["CodeUri"] == "../workload/payment_service/"
    assert fn["Handler"] == "app.handler.lambda_handler"
    env_vars = fn["Environment"]["Variables"]
    assert env_vars["ORDERS_TABLE"] == {"Ref": "OrdersTable"}
    assert env_vars["IDEMPOTENCY_TABLE"] == {"Ref": "PaymentIdempotencyTable"}
    assert env_vars["INVENTORY_FUNCTION_ARN"] == {
        "Fn::GetAtt": ["InventoryRouterFunction", "Arn"]
    }

    # No public API Gateway route on Payment Service.
    events = fn["Events"]
    assert set(events.keys()) == {"PaymentQueueEvent"}
    sqs_event = events["PaymentQueueEvent"]
    assert sqs_event["Type"] == "SQS"
    assert sqs_event["Properties"]["FunctionResponseTypes"] == [
        "ReportBatchItemFailures"
    ]

    statements = fn["Policies"][0]["Statement"]
    actions_by_sid = {stmt["Sid"]: set(stmt["Action"]) for stmt in statements}
    resources_by_sid = {stmt["Sid"]: stmt["Resource"] for stmt in statements}
    assert actions_by_sid["OrdersConditionalUpdates"] == {
        "dynamodb:GetItem",
        "dynamodb:UpdateItem",
    }
    assert actions_by_sid["PaymentIdempotencyPersistence"] == {
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:DeleteItem",
    }
    assert actions_by_sid["InvokeInventoryService"] == {"lambda:InvokeFunction"}
    assert resources_by_sid["InvokeInventoryService"] == {
        "Fn::GetAtt": ["InventoryRouterFunction", "Arn"]
    }

    # No wildcard IAM resources.
    for stmt in statements:
        assert stmt["Resource"] != "*"
