"""Unit and transaction tests for DynamoDBInventoryRepository."""

import pytest

from app.exceptions import (
    IdempotencyConflictError,
    InsufficientInventoryError,
    ReservationNotFoundError,
    ReservationStateConflictError,
)
from app.models import InventoryItem
from app.repository import DynamoDBInventoryRepository


@pytest.fixture
def repo(dynamodb_client) -> DynamoDBInventoryRepository:
    return DynamoDBInventoryRepository(
        inventory_table="autorecover-inventory",
        reservations_table="autorecover-reservations",
        dynamodb_client=dynamodb_client,
    )


def test_reserve_multi_sku_deducts_atomically(repo: DynamoDBInventoryRepository) -> None:
    res = repo.reserve(
        order_id="order-101",
        items=[
            InventoryItem(sku="SKU-123", quantity=3),
            InventoryItem(sku="SKU-456", quantity=2),
        ],
        idempotency_key="order-101-reservation",
    )
    assert res["reservation_id"] == "res-order-101"
    assert res["status"] == "RESERVED"

    stock_123 = repo.get_stock("SKU-123")
    stock_456 = repo.get_stock("SKU-456")
    assert stock_123["available_qty"] == 17
    assert stock_123["reserved_qty"] == 3
    assert stock_456["available_qty"] == 8
    assert stock_456["reserved_qty"] == 2


def test_reserve_rolls_back_all_skus_when_one_is_insufficient(
    repo: DynamoDBInventoryRepository,
) -> None:
    with pytest.raises(InsufficientInventoryError) as exc_info:
        repo.reserve(
            order_id="order-102",
            items=[
                InventoryItem(sku="SKU-123", quantity=5),
                InventoryItem(sku="SKU-EMPTY", quantity=1),
            ],
            idempotency_key="order-102-reservation",
        )

    assert exc_info.value.details == {"sku": "SKU-EMPTY"}
    assert repo.get_stock("SKU-123")["available_qty"] == 20
    assert repo.get_stock("SKU-123")["reserved_qty"] == 0
    assert repo.get_reservation("res-order-102") is None


def test_reserve_missing_sku_raises_insufficient_inventory(
    repo: DynamoDBInventoryRepository,
) -> None:
    with pytest.raises(InsufficientInventoryError) as exc_info:
        repo.reserve(
            order_id="order-103",
            items=[InventoryItem(sku="SKU-UNKNOWN", quantity=1)],
            idempotency_key="order-103-reservation",
        )
    assert exc_info.value.details == {"sku": "SKU-UNKNOWN"}


def test_reserve_is_idempotent_even_when_remaining_stock_is_zero(
    repo: DynamoDBInventoryRepository,
) -> None:
    first = repo.reserve(
        order_id="order-104",
        items=[InventoryItem(sku="SKU-456", quantity=10)],
        idempotency_key="order-104-reservation",
    )
    assert repo.get_stock("SKU-456")["available_qty"] == 0

    retry = repo.reserve(
        order_id="order-104",
        items=[InventoryItem(sku="SKU-456", quantity=10)],
        idempotency_key="order-104-reservation",
    )
    assert retry == first
    assert repo.get_stock("SKU-456")["reserved_qty"] == 10


def test_reserve_conflicting_payload_raises_idempotency_conflict(
    repo: DynamoDBInventoryRepository,
) -> None:
    repo.reserve(
        order_id="order-105",
        items=[InventoryItem(sku="SKU-123", quantity=2)],
        idempotency_key="order-105-reservation",
    )
    with pytest.raises(IdempotencyConflictError):
        repo.reserve(
            order_id="order-105",
            items=[InventoryItem(sku="SKU-123", quantity=4)],
            idempotency_key="order-105-reservation",
        )


def test_release_and_confirm_lifecycle_transitions(
    repo: DynamoDBInventoryRepository,
) -> None:
    repo.reserve(
        order_id="order-106",
        items=[InventoryItem(sku="SKU-123", quantity=5)],
        idempotency_key="order-106-reservation",
    )
    released = repo.release(
        reservation_id="res-order-106",
        idempotency_key="order-106-release",
    )
    assert released == {"reservation_id": "res-order-106", "status": "RELEASED"}
    assert repo.get_stock("SKU-123")["available_qty"] == 20
    assert repo.get_stock("SKU-123")["reserved_qty"] == 0

    # Idempotent repeat release
    assert repo.release(
        reservation_id="res-order-106",
        idempotency_key="order-106-release-2",
    ) == {"reservation_id": "res-order-106", "status": "RELEASED"}

    # Confirming a released reservation fails cleanly
    with pytest.raises(ReservationStateConflictError):
        repo.confirm(
            reservation_id="res-order-106",
            idempotency_key="order-106-confirm",
        )


def test_confirm_clears_reserved_qty_and_blocks_release(
    repo: DynamoDBInventoryRepository,
) -> None:
    repo.reserve(
        order_id="order-107",
        items=[InventoryItem(sku="SKU-123", quantity=6)],
        idempotency_key="order-107-reservation",
    )
    confirmed = repo.confirm(
        reservation_id="res-order-107",
        idempotency_key="order-107-confirm",
    )
    assert confirmed == {"reservation_id": "res-order-107", "status": "CONFIRMED"}
    assert repo.get_stock("SKU-123")["available_qty"] == 14
    assert repo.get_stock("SKU-123")["reserved_qty"] == 0

    # Idempotent repeat confirm
    assert repo.confirm(
        reservation_id="res-order-107",
        idempotency_key="order-107-confirm-2",
    ) == {"reservation_id": "res-order-107", "status": "CONFIRMED"}

    with pytest.raises(ReservationStateConflictError):
        repo.release(
            reservation_id="res-order-107",
            idempotency_key="order-107-release",
        )


def test_release_missing_reservation_raises_not_found(
    repo: DynamoDBInventoryRepository,
) -> None:
    with pytest.raises(ReservationNotFoundError):
        repo.release(
            reservation_id="res-missing",
            idempotency_key="missing-release",
        )
