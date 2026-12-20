import pytest
from unittest.mock import MagicMock
from botocore.exceptions import ClientError

from app.repositories.dynamodb import DynamoDBOrderRepository


@pytest.fixture
def repository():
    dynamodb = MagicMock()

    repo = DynamoDBOrderRepository(
        dynamodb_resource=dynamodb,
        orders_table_name="autorecover-orders",
        idempotency_table_name="autorecover-idempotency",
    )

    return repo


@pytest.fixture
def sample_order():
    return {
        "order_id": "order-test-001",
        "customer_id": "customer-test-001",
        "items": [
            {"sku": "SKU-123", "quantity": 2}
        ],
        "reservation_id": "res-test-001",
        "status": "PENDING_PAYMENT",
        "idempotency_key": "checkout-test-001",
        "request_hash": "sample-hash",
        "message": "Order accepted for asynchronous payment processing",
    }


def test_save_order_uses_dynamodb_transaction(repository, sample_order):
    result = repository.save_order(sample_order)

    repository.dynamodb_client.transact_write_items.assert_called_once()

    transaction = (
        repository.dynamodb_client
        .transact_write_items.call_args.kwargs["TransactItems"]
    )

    assert len(transaction) == 2

    order_put = transaction[0]["Put"]
    idempotency_update = transaction[1]["Update"]

    assert order_put["TableName"] == "autorecover-orders"
    assert order_put["Item"]["order_id"]["S"] == "order-test-001"

    assert idempotency_update["TableName"] == "autorecover-idempotency"
    assert (
        idempotency_update["Key"]["idempotency_lookup"]["S"]
        == "customer-test-001#checkout-test-001"
    )

    assert result["order_id"] == "order-test-001"
    assert "created_at" in result
    assert "updated_at" in result


def test_save_order_requires_in_progress_idempotency_record(
    repository,
    sample_order,
):
    repository.save_order(sample_order)

    transaction = (
        repository.dynamodb_client
        .transact_write_items.call_args.kwargs["TransactItems"]
    )

    condition = transaction[1]["Update"]["ConditionExpression"]

    assert "attribute_exists(idempotency_lookup)" in condition
    assert "#status = :in_progress" in condition
    assert "order_id = :order_id" in condition


def test_save_order_propagates_transaction_failure(
    repository,
    sample_order,
):
    repository.dynamodb_client.transact_write_items.side_effect = (
        ClientError(
            {
                "Error": {
                    "Code": "TransactionCanceledException",
                    "Message": "Transaction cancelled",
                }
            },
            "TransactWriteItems",
        )
    )

    with pytest.raises(ClientError):
        repository.save_order(sample_order)


def test_claim_idempotency_returns_true_on_success(repository):
    result = repository.claim_idempotency(
        "customer-001",
        "key-001",
        "hash-001",
        "order-001",
    )

    assert result is True
    repository.idempotency_table.put_item.assert_called_once()


def test_claim_idempotency_returns_false_on_duplicate(repository):
    repository.idempotency_table.put_item.side_effect = ClientError(
        {
            "Error": {
                "Code": "ConditionalCheckFailedException",
                "Message": "Condition failed",
            }
        },
        "PutItem",
    )

    result = repository.claim_idempotency(
        "customer-001",
        "key-001",
        "hash-001",
        "order-001",
    )

    assert result is False
