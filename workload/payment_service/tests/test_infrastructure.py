"""SAM infrastructure validation tests for Payment Service deployment."""

from pathlib import Path
import yaml


def _load_template() -> dict:
    template_path = Path(__file__).resolve().parents[3] / "infrastructure" / "template.yaml"
    assert template_path.exists()
    raw = template_path.read_text(encoding="utf-8")
    # Preserve standard YAML intrinsic syntax (Ref:, Fn::GetAtt:) used by this repo.
    assert "!Ref " not in raw
    assert "!GetAtt " not in raw
    return yaml.safe_load(raw)


def test_existing_inventory_resources_preserved() -> None:
    resources = _load_template()["Resources"]
    assert "InventoryTable" in resources
    assert "ReservationsTable" in resources
    assert "InventoryServiceAFunction" in resources
    assert "InventoryServiceBFunction" in resources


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
    fn = resources["PaymentServiceFunction"]["Properties"]

    assert fn["CodeUri"] == "../workload/payment_service/"
    assert fn["Handler"] == "app.handler.lambda_handler"
    assert fn["Environment"]["Variables"]["INVENTORY_FUNCTION_ARN"] == {
        "Fn::GetAtt": ["InventoryServiceAFunction", "Arn"]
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

    # No wildcard IAM resources.
    for stmt in statements:
        assert stmt["Resource"] != "*"
