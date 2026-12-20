
from uuid import uuid4
import hashlib
import json

from app.models import (
    CheckoutRequest,
    InventoryReservationRequest,
    InventoryReservationResponse,
)

from app.repositories.memory import InMemoryOrderRepository


class InventoryError(Exception):
    pass


class InventoryUnavailableError(Exception):
    pass


class IdempotencyConflictError(Exception):
    pass


class OrderPersistenceError(Exception):
    """Raised when an order cannot be persisted."""
    pass


class CompensationError(Exception):
    """Raised when inventory rollback also fails."""
    pass


class MockInventoryRouter:

    def __init__(self):
        self.available_stock = {
            "SKU-123": 100,
            "SKU-456": 50,
            "SKU-789": 0,
        }

        # Track active reservations for possible rollback.
        self.reservations = {}

    def reserve_inventory(
        self,
        request: InventoryReservationRequest
    ) -> InventoryReservationResponse:

        # Validate all items first.
        for item in request.items:
            available = self.available_stock.get(item.sku, 0)

            if available < item.quantity:
                raise InventoryError(
                    f"Insufficient inventory for SKU: {item.sku}"
                )

        # Deduct stock.
        for item in request.items:
            self.available_stock[item.sku] -= item.quantity

        reservation_id = f"res-{uuid4().hex[:12]}"

        # Save reservation details for rollback.
        self.reservations[reservation_id] = [
            {
                "sku": item.sku,
                "quantity": item.quantity
            }
            for item in request.items
        ]

        return InventoryReservationResponse(
            reservation_id=reservation_id,
            status="RESERVED",
            items=request.items,
        )

    def release_reservation(self, reservation_id: str, order_id: str):

        if reservation_id not in self.reservations:
            raise InventoryError(
                f"Reservation not found: {reservation_id}"
            )

        items = self.reservations.pop(reservation_id)

        # Restore the reserved stock.
        for item in items:
            self.available_stock[item["sku"]] += item["quantity"]

        return True


class OrderService:

    def __init__(
        self,
        inventory_router=None,
        order_repository=None
    ):
        self.inventory_router = (
            inventory_router
            if inventory_router is not None
            else MockInventoryRouter()
        )

        self.order_repository = (
            order_repository
            if order_repository is not None
            else InMemoryOrderRepository()
        )

    @staticmethod
    def generate_request_hash(request: CheckoutRequest) -> str:

        payload = {
            "customer_id": request.customer_id,
            "items": [
                {
                    "sku": item.sku,
                    "quantity": item.quantity
                }
                for item in request.items
            ]
        }

        canonical_payload = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":")
        )

        return hashlib.sha256(
            canonical_payload.encode("utf-8")
        ).hexdigest()

    def checkout(self, request: CheckoutRequest):

        # 1. Calculate request fingerprint.
        request_hash = self.generate_request_hash(request)

        # 2. Check whether this key has already been used.
        existing_order = (
            self.order_repository.get_order_by_idempotency_key(
                request.customer_id,
                request.idempotency_key
            )
        )

        if existing_order:

            if existing_order["request_hash"] != request_hash:
                raise IdempotencyConflictError(
                    "Idempotency key was reused with a different request"
                )

            status = existing_order.get(
                "idempotency_status",
                existing_order.get("status")
            )

            if status == "COMPLETED":
                return existing_order

            if status != "FAILED":
                raise IdempotencyConflictError(
                    "A checkout with this idempotency key is already in progress."
                )

        # 3. Generate order ID.
        order_id = f"order-{uuid4().hex[:12]}"

        # 4. Atomically claim the idempotency key.
        claimed = self.order_repository.claim_idempotency(
            request.customer_id,
            request.idempotency_key,
            request_hash,
            order_id
        )

        if not claimed:

            # Another request may have claimed the key simultaneously.
            existing_order = (
                self.order_repository.get_order_by_idempotency_key(
                    request.customer_id,
                    request.idempotency_key
                )
            )

            if existing_order:
                if existing_order["request_hash"] != request_hash:
                    raise IdempotencyConflictError(
                        "Idempotency key was reused with a different request"
                    )

                if existing_order.get("idempotency_status") == "COMPLETED":
                    return existing_order

            raise IdempotencyConflictError(
                "Checkout is already being processed."
            )

        # 5. Reserve inventory.
        reservation_request = InventoryReservationRequest(
            order_id=order_id,
            items=request.items,
            idempotency_key=f"{order_id}-reservation",
        )

        try:
            reservation = self.inventory_router.reserve_inventory(
                reservation_request
            )

        except Exception:
            self.order_repository.mark_idempotency_failed(
                request.customer_id,
                request.idempotency_key
            )
            raise

        # 6. Construct the order.
        order_record = {
            "order_id": order_id,
            "customer_id": request.customer_id,
            "items": [
                item.model_dump() for item in request.items
            ],
            "reservation_id": reservation.reservation_id,
            "status": "PENDING_PAYMENT",
            "idempotency_key": request.idempotency_key,
            "request_hash": request_hash,
            "message": "Order accepted for asynchronous payment processing",
        }

        # 7. Persist the order.
        try:
            return self.order_repository.save_order(order_record)

        except Exception as persistence_error:

            try:
                self.inventory_router.release_reservation(
                    reservation.reservation_id,
                    order_id,
                )

            except Exception as rollback_error:
                # Keep the idempotency record IN_PROGRESS.
                # A retry must not reserve inventory again while
                # the original reservation may still be active.
                raise CompensationError(
                    f"Order persistence failed: {persistence_error}. "
                    f"Inventory rollback also failed: {rollback_error}. "
                    f"Reservation ID: {reservation.reservation_id}"
                ) from rollback_error

            # Only mark FAILED after rollback succeeds.
            self.order_repository.mark_idempotency_failed(
                request.customer_id,
                request.idempotency_key
            )

            raise OrderPersistenceError(
                "Order could not be saved. Inventory reservation "
                "was successfully released."
            ) from persistence_error