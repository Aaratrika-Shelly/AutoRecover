"""Tests for conditional DynamoDB order state transitions."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from app.exceptions import OrderNotFoundError, OrderStateConflictError
from app.repository import DynamoDBOrderRepository
from tests.conftest import ThreadSafeDynamoDBProxy, seed_order


@pytest.fixture
def repo(dynamodb_client) -> DynamoDBOrderRepository:
    return DynamoDBOrderRepository(
        orders_table="autorecover-orders",
        dynamodb_client=dynamodb_client,
    )


def test_transition_pending_to_paid(repo: DynamoDBOrderRepository, dynamodb_client) -> None:
    seed_order(dynamodb_client, order_id="order-1", status="PENDING_PAYMENT")

    result = repo.transition_from_pending(order_id="order-1", target_status="PAID")

    assert result["transitioned"] is True
    assert result["order"]["status"] == "PAID"
    assert result["order"]["payment_outcome"] == "PAID"
    stored = repo.get_order("order-1")
    assert stored["status"] == "PAID"


def test_transition_pending_to_payment_failed(
    repo: DynamoDBOrderRepository, dynamodb_client
) -> None:
    seed_order(dynamodb_client, order_id="order-2", status="PENDING_PAYMENT")

    result = repo.transition_from_pending(
        order_id="order-2", target_status="PAYMENT_FAILED"
    )

    assert result["transitioned"] is True
    assert result["order"]["status"] == "PAYMENT_FAILED"
    assert result["order"]["payment_outcome"] == "PAYMENT_FAILED"


def test_missing_order_raises_not_found(repo: DynamoDBOrderRepository) -> None:
    with pytest.raises(OrderNotFoundError):
        repo.transition_from_pending(order_id="order-missing", target_status="PAID")


@pytest.mark.parametrize(
    ("existing_status", "attempted_status"),
    [
        ("PAID", "PAYMENT_FAILED"),
        ("PAYMENT_FAILED", "PAID"),
        ("CANCELLED", "PAID"),
        ("CANCELLED", "PAYMENT_FAILED"),
        ("PAID", "PAID"),
        ("PAYMENT_FAILED", "PAYMENT_FAILED"),
    ],
)
def test_non_pending_order_never_overwritten(
    repo: DynamoDBOrderRepository,
    dynamodb_client,
    existing_status: str,
    attempted_status: str,
) -> None:
    seed_order(dynamodb_client, order_id="order-locked", status=existing_status)

    result = repo.transition_from_pending(
        order_id="order-locked",
        target_status=attempted_status,
    )

    assert result["transitioned"] is False
    assert result["order"]["status"] == existing_status
    assert repo.get_order("order-locked")["status"] == existing_status


def test_compensation_pending_preserves_outcome_and_resolves(
    repo: DynamoDBOrderRepository, dynamodb_client
) -> None:
    seed_order(dynamodb_client, order_id="order-comp", status="PAID", payment_outcome="PAID")

    comp = repo.mark_compensation_pending(
        order_id="order-comp",
        payment_outcome="PAID",
        error_message="Inventory confirm timed out",
    )
    assert comp["status"] == "COMPENSATION_PENDING"
    assert comp["payment_outcome"] == "PAID"
    assert comp["compensation_error"] == "Inventory confirm timed out"

    # Cannot flip PAID compensation into PAYMENT_FAILED
    with pytest.raises(OrderStateConflictError):
        repo.mark_compensation_pending(
            order_id="order-comp",
            payment_outcome="PAYMENT_FAILED",
            error_message="Conflicting failure",
        )

    resolved = repo.resolve_compensation_pending(
        order_id="order-comp",
        payment_outcome="PAID",
    )
    assert resolved["status"] == "PAID"
    assert resolved["payment_outcome"] == "PAID"
    assert resolved["compensation_error"] is None


def test_concurrent_conflicting_transitions_allow_exactly_one_winner(
    dynamodb_client,
) -> None:
    safe_client = ThreadSafeDynamoDBProxy(dynamodb_client)
    repo = DynamoDBOrderRepository(
        orders_table="autorecover-orders",
        dynamodb_client=safe_client,
    )
    seed_order(dynamodb_client, order_id="order-race", status="PENDING_PAYMENT")

    targets = ["PAID", "PAYMENT_FAILED"] * 5

    def attempt(target: str) -> dict:
        return repo.transition_from_pending(
            order_id="order-race",
            target_status=target,
        )

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, targets))

    winners = [r for r in results if r["transitioned"]]
    assert len(winners) == 1
    committed_status = winners[0]["order"]["status"]
    assert all(r["order"]["status"] == committed_status for r in results)
    assert repo.get_order("order-race")["status"] == committed_status
