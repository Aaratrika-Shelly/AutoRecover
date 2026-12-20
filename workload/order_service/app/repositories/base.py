
from abc import ABC, abstractmethod
from typing import Optional


class OrderRepository(ABC):

    @abstractmethod
    def save_order(self, order: dict) -> dict:
        pass

    @abstractmethod
    def get_order(self, order_id: str) -> Optional[dict]:
        pass

    @abstractmethod
    def get_order_by_idempotency_key(
        self,
        customer_id: str,
        idempotency_key: str
    ) -> Optional[dict]:
        pass

    @abstractmethod
    def claim_idempotency(
        self,
        customer_id: str,
        idempotency_key: str,
        request_hash: str,
        order_id: str
    ) -> bool:
        pass

    @abstractmethod
    def mark_idempotency_failed(
        self,
        customer_id: str,
        idempotency_key: str
    ):
        pass
