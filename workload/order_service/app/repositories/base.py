
from abc import ABC, abstractmethod
from typing import Optional


class OrderRepository(ABC):
    """
    Abstract interface for order persistence.

    Implementations may use DynamoDB, an in-memory store,
    or another database.
    """

    @abstractmethod
    def save_order(self, order: dict) -> dict:
        pass

    @abstractmethod
    def get_order(self, order_id: str) -> Optional[dict]:
        pass

    @abstractmethod
    def get_order_by_idempotency_key(
        self, idempotency_key: str
    ) -> Optional[dict]:
        pass
