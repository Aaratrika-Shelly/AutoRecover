"""Business logic layer for shared Inventory Services A and B."""

from collections import OrderedDict
from typing import Any

from app.config import Settings
from app.models import (
    ConfirmReservationRequest,
    ConfirmResponse,
    HealthCheckResponse,
    InventoryItem,
    ReleaseReservationRequest,
    ReleaseResponse,
    ReservationResponse,
    ReserveInventoryRequest,
)
from app.repository import DynamoDBInventoryRepository, utc_now_iso


class InventoryService:
    """Shared inventory service backing both Primary (A) and Standby (B) Lambdas."""

    def __init__(
        self,
        *,
        repository: DynamoDBInventoryRepository,
        settings: Settings,
    ) -> None:
        self._repository = repository
        self._settings = settings

    @property
    def settings(self) -> Settings:
        return self._settings

    def reserve(self, request: ReserveInventoryRequest) -> ReservationResponse:
        """Reserve inventory atomically, aggregating any duplicate SKUs first."""
        aggregated_items = self._aggregate_items(request.items)
        result = self._repository.reserve(
            order_id=request.order_id,
            items=aggregated_items,
            idempotency_key=request.idempotency_key,
        )
        return ReservationResponse.model_validate(result)

    def release(self, request: ReleaseReservationRequest) -> ReleaseResponse:
        """Release a previously reserved inventory batch."""
        result = self._repository.release(
            reservation_id=request.reservation_id,
            idempotency_key=request.idempotency_key,
        )
        return ReleaseResponse.model_validate(result)

    def confirm(self, request: ConfirmReservationRequest) -> ConfirmResponse:
        """Confirm a reservation once asynchronous payment succeeds."""
        result = self._repository.confirm(
            reservation_id=request.reservation_id,
            idempotency_key=request.idempotency_key,
        )
        return ConfirmResponse.model_validate(result)

    def health_check(self) -> HealthCheckResponse:
        """Return instance health payload conforming to api-contracts.md."""
        return HealthCheckResponse(
            status="healthy",
            service=self._settings.service_id,
            timestamp=utc_now_iso(),
        )

    def get_stock(self, sku: str) -> dict[str, Any] | None:
        """Return current authoritative stock record for a SKU."""
        return self._repository.get_stock(sku)

    @staticmethod
    def _aggregate_items(items: list[InventoryItem]) -> list[InventoryItem]:
        """Merge duplicate SKUs so DynamoDB TransactWriteItems updates each SKU once."""
        totals: OrderedDict[str, int] = OrderedDict()
        for item in items:
            totals[item.sku] = totals.get(item.sku, 0) + item.quantity
        return [
            InventoryItem(sku=sku, quantity=quantity)
            for sku, quantity in totals.items()
        ]
