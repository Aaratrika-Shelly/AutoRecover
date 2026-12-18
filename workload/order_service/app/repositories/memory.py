
from copy import deepcopy
from threading import Lock
from typing import Optional

from app.repositories.base import OrderRepository


class InMemoryOrderRepository(OrderRepository):
    """Temporary thread-safe in-memory order repository."""

    def __init__(self):
        self.orders = {}
        self.idempotency_index = {}
        self.lock = Lock()

    def save_order(self, order: dict) -> dict:

        with self.lock:
            order_id = order["order_id"]

            idempotency_key = (
                order["customer_id"],
                order["idempotency_key"]
            )

            if idempotency_key in self.idempotency_index:
                raise ValueError(
                    "An order with this customer and "
                    "idempotency key already exists"
                )

            stored_order = deepcopy(order)

            self.orders[order_id] = stored_order
            self.idempotency_index[idempotency_key] = order_id

            return deepcopy(stored_order)

    def get_order(self, order_id: str) -> Optional[dict]:

        with self.lock:
            order = self.orders.get(order_id)
            return deepcopy(order) if order else None

    def get_order_by_idempotency_key(
        self,
        customer_id: str,
        idempotency_key: str
    ) -> Optional[dict]:

        with self.lock:
            lookup_key = (customer_id, idempotency_key)

            order_id = self.idempotency_index.get(lookup_key)

            if order_id is None:
                return None

            return deepcopy(self.orders[order_id])
