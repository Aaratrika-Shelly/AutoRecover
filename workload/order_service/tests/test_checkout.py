
from app.models import CheckoutRequest
from app.services import (
    OrderService,
    MockInventoryRouter,
    InventoryError,
    InventoryUnavailableError,
    IdempotencyConflictError,
    OrderPersistenceError,
    CompensationError,
)
from app.repositories.memory import InMemoryOrderRepository


def make_request(
    customer_id="test-customer",
    sku="SKU-123",
    quantity=2,
    key="test-key",
):
    return CheckoutRequest(
        customer_id=customer_id,
        items=[{"sku": sku, "quantity": quantity}],
        idempotency_key=key,
    )


def test_successful_checkout():
    inventory = MockInventoryRouter()
    repository = InMemoryOrderRepository()
    service = OrderService(inventory, repository)

    result = service.checkout(make_request())

    assert result["status"] == "PENDING_PAYMENT"
    assert inventory.available_stock["SKU-123"] == 98
    assert len(inventory.reservations) == 1


def test_insufficient_inventory():
    inventory = MockInventoryRouter()
    service = OrderService(inventory, InMemoryOrderRepository())

    try:
        service.checkout(make_request(sku="SKU-789"))
        assert False, "Expected InventoryError"
    except InventoryError:
        assert inventory.available_stock["SKU-789"] == 0


def test_duplicate_request_returns_existing_order():
    inventory = MockInventoryRouter()
    service = OrderService(inventory, InMemoryOrderRepository())
    request = make_request()

    first = service.checkout(request)
    stock_after_first = inventory.available_stock["SKU-123"]

    second = service.checkout(request)

    assert first["order_id"] == second["order_id"]
    assert inventory.available_stock["SKU-123"] == stock_after_first
    assert len(inventory.reservations) == 1


def test_same_key_different_payload_raises_conflict():
    service = OrderService(
        MockInventoryRouter(),
        InMemoryOrderRepository(),
    )

    service.checkout(make_request(quantity=2))

    try:
        service.checkout(make_request(quantity=3))
        assert False, "Expected IdempotencyConflictError"
    except IdempotencyConflictError:
        pass


class FailingOrderRepository(InMemoryOrderRepository):
    def save_order(self, order):
        raise RuntimeError("Simulated persistence failure")


class FailingRollbackRouter(MockInventoryRouter):
    def release_reservation(self, reservation_id):
        raise RuntimeError("Simulated rollback failure")


class UnavailableInventoryRouter(MockInventoryRouter):
    def reserve_inventory(self, request):
        raise InventoryUnavailableError("Inventory unavailable")


def test_persistence_failure_releases_inventory():
    inventory = MockInventoryRouter()
    repository = FailingOrderRepository()
    service = OrderService(inventory, repository)

    try:
        service.checkout(make_request())
        assert False, "Expected OrderPersistenceError"
    except OrderPersistenceError:
        assert inventory.available_stock["SKU-123"] == 100
        assert len(inventory.reservations) == 0

    record = repository.get_order_by_idempotency_key(
        "test-customer", "test-key"
    )
    assert record["status"] == "FAILED"


def test_rollback_failure_preserves_in_progress_status():
    inventory = FailingRollbackRouter()
    repository = FailingOrderRepository()
    service = OrderService(inventory, repository)

    try:
        service.checkout(make_request())
        assert False, "Expected CompensationError"
    except CompensationError:
        pass

    record = repository.get_order_by_idempotency_key(
        "test-customer", "test-key"
    )

    assert inventory.available_stock["SKU-123"] == 98
    assert len(inventory.reservations) == 1
    assert record["status"] == "IN_PROGRESS"


def test_inventory_unavailability_propagates():
    service = OrderService(
        UnavailableInventoryRouter(),
        InMemoryOrderRepository(),
    )

    try:
        service.checkout(make_request())
        assert False, "Expected InventoryUnavailableError"
    except InventoryUnavailableError:
        pass
