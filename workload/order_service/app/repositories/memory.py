
from copy import deepcopy
from threading import Lock
from typing import Optional

from app.repositories.base import OrderRepository


class InMemoryOrderRepository(OrderRepository):
    """Thread-safe in-memory repository for testing."""

    def __init__(self):
        self.orders = {}
        self.idempotency_index = {}
        self.idempotency_records = {}
        self.lock = Lock()

    @staticmethod
    def _lookup_key(customer_id, idempotency_key):
        return f"{customer_id}#{idempotency_key}"

    def claim_idempotency(
        self,
        customer_id: str,
        idempotency_key: str,
        request_hash: str,
        order_id: str
    ) -> bool:

        with self.lock:
            lookup_key = self._lookup_key(
                customer_id,
                idempotency_key
            )

            existing = self.idempotency_records.get(lookup_key)

            if existing:

                if existing["status"] != "FAILED":
                    return False

                if existing["request_hash"] != request_hash:
                    return False

            self.idempotency_records[lookup_key] = {
                "request_hash": request_hash,
                "order_id": order_id,
                "status": "IN_PROGRESS"
            }

            return True

    def mark_idempotency_failed(
        self,
        customer_id: str,
        idempotency_key: str
    ):

        with self.lock:
            lookup_key = self._lookup_key(
                customer_id,
                idempotency_key
            )

            record = self.idempotency_records.get(lookup_key)

            if record:
                record["status"] = "FAILED"

    def save_order(self, order: dict) -> dict:

        with self.lock:
            order_id = order["order_id"]

            lookup_key = self._lookup_key(
                order["customer_id"],
                order["idempotency_key"]
            )

            record = self.idempotency_records.get(lookup_key)

            if record is None:
                raise ValueError("Idempotency key was not claimed")

            if record["order_id"] != order_id:
                raise ValueError("Idempotency claim does not match order")

            if order_id in self.orders:
                raise ValueError("Order already exists")

            stored_order = deepcopy(order)

            self.orders[order_id] = stored_order
            self.idempotency_index[lookup_key] = order_id

            record["status"] = "COMPLETED"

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
            lookup_key = self._lookup_key(
                customer_id,
                idempotency_key
            )

            record = self.idempotency_records.get(lookup_key)

            if record is None:
                return None

            order_id = record["order_id"]
            order = self.orders.get(order_id)

            if order:
                result = deepcopy(order)
                result["request_hash"] = record["request_hash"]
                result["idempotency_status"] = record["status"]
                return result

            return {
                **deepcopy(record),
                "idempotency_status": record["status"]
            }
