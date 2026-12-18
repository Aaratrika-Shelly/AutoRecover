"""DynamoDB data access layer for shared Inventory Services A and B."""

from datetime import datetime, timezone
from typing import Any
import boto3
from botocore.exceptions import ClientError

from app.exceptions import (
    IdempotencyConflictError,
    InsufficientInventoryError,
    ReservationNotFoundError,
    ReservationStateConflictError,
    ValidationDomainError,
)
from app.models import InventoryItem

_MAX_ITEMS_PER_TRANSACTION = 99


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as RFC 3339 / ISO 8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DynamoDBInventoryRepository:
    """Atomic, concurrency-safe DynamoDB repository shared by Inventory A and B."""

    def __init__(
        self,
        *,
        inventory_table: str,
        reservations_table: str,
        dynamodb_client: Any | None = None,
    ) -> None:
        self._inventory_table = inventory_table
        self._reservations_table = reservations_table
        self._client = dynamodb_client or boto3.client("dynamodb")

    def get_stock(self, sku: str) -> dict[str, Any] | None:
        """Read authoritative stock record for a SKU using strong consistency."""
        response = self._client.get_item(
            TableName=self._inventory_table,
            Key={"sku": {"S": sku}},
            ConsistentRead=True,
        )
        raw = response.get("Item")
        if not raw:
            return None
        return {
            "sku": raw["sku"]["S"],
            "available_qty": int(raw["available_qty"]["N"]),
            "reserved_qty": int(raw["reserved_qty"]["N"]),
            "updated_at": raw.get("updated_at", {}).get("S"),
            "version": int(raw.get("version", {}).get("N", "0")),
        }

    def get_reservation(self, reservation_id: str) -> dict[str, Any] | None:
        """Read a reservation record using strong consistency."""
        response = self._client.get_item(
            TableName=self._reservations_table,
            Key={"reservation_id": {"S": reservation_id}},
            ConsistentRead=True,
        )
        raw = response.get("Item")
        if not raw:
            return None
        items = [
            {
                "sku": entry["M"]["sku"]["S"],
                "quantity": int(entry["M"]["quantity"]["N"]),
            }
            for entry in raw["items"]["L"]
        ]
        return {
            "reservation_id": raw["reservation_id"]["S"],
            "order_id": raw["order_id"]["S"],
            "items": items,
            "status": raw["status"]["S"],
            "idempotency_key": raw["idempotency_key"]["S"],
            "created_at": raw["created_at"]["S"],
            "updated_at": raw["updated_at"]["S"],
        }

    def reserve(
        self,
        *,
        order_id: str,
        items: list[InventoryItem],
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Atomically deduct available_qty, increment reserved_qty, and create reservation."""
        if len(items) > _MAX_ITEMS_PER_TRANSACTION:
            raise ValidationDomainError(
                f"Cannot reserve more than {_MAX_ITEMS_PER_TRANSACTION} distinct SKUs in one transaction"
            )

        reservation_id = f"res-{order_id}"
        now = utc_now_iso()
        serialized_items = [self._serialize_item(item) for item in items]

        transact_items: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self._inventory_table,
                    "Key": {"sku": {"S": item.sku}},
                    "ConditionExpression": "attribute_exists(sku) AND available_qty >= :qty",
                    "UpdateExpression": (
                        "SET available_qty = available_qty - :qty, "
                        "reserved_qty = reserved_qty + :qty, "
                        "updated_at = :now, "
                        "version = if_not_exists(version, :zero) + :one"
                    ),
                    "ExpressionAttributeValues": {
                        ":qty": {"N": str(item.quantity)},
                        ":now": {"S": now},
                        ":zero": {"N": "0"},
                        ":one": {"N": "1"},
                    },
                }
            }
            for item in items
        ]

        transact_items.append(
            {
                "Put": {
                    "TableName": self._reservations_table,
                    "Item": {
                        "reservation_id": {"S": reservation_id},
                        "order_id": {"S": order_id},
                        "items": {"L": serialized_items},
                        "status": {"S": "RESERVED"},
                        "idempotency_key": {"S": idempotency_key},
                        "created_at": {"S": now},
                        "updated_at": {"S": now},
                    },
                    "ConditionExpression": "attribute_not_exists(reservation_id)",
                }
            }
        )

        try:
            self._client.transact_write_items(TransactItems=transact_items)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            return self._handle_reserve_cancellation(
                exc=exc,
                reservation_id=reservation_id,
                order_id=order_id,
                items=items,
                idempotency_key=idempotency_key,
            )

        return {
            "reservation_id": reservation_id,
            "status": "RESERVED",
            "items": [{"sku": item.sku, "quantity": item.quantity} for item in items],
        }

    def release(self, *, reservation_id: str, idempotency_key: str) -> dict[str, Any]:
        """Atomically and idempotently release a RESERVED reservation and restore stock."""
        return self._transition_reservation(
            reservation_id=reservation_id,
            target_status="RELEASED",
            restore_available=True,
        )

    def confirm(self, *, reservation_id: str, idempotency_key: str) -> dict[str, Any]:
        """Atomically and idempotently confirm a RESERVED reservation after payment."""
        return self._transition_reservation(
            reservation_id=reservation_id,
            target_status="CONFIRMED",
            restore_available=False,
        )

    def _transition_reservation(
        self,
        *,
        reservation_id: str,
        target_status: str,
        restore_available: bool,
    ) -> dict[str, Any]:
        existing = self.get_reservation(reservation_id)
        if existing is None:
            raise ReservationNotFoundError(reservation_id)
        if existing["status"] == target_status:
            return {"reservation_id": reservation_id, "status": target_status}
        if existing["status"] != "RESERVED":
            raise ReservationStateConflictError(
                reservation_id, existing["status"], target_status
            )

        now = utc_now_iso()
        transact_items: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self._reservations_table,
                    "Key": {"reservation_id": {"S": reservation_id}},
                    "ConditionExpression": "#s = :reserved",
                    "UpdateExpression": "SET #s = :target, updated_at = :now",
                    "ExpressionAttributeNames": {"#s": "status"},
                    "ExpressionAttributeValues": {
                        ":reserved": {"S": "RESERVED"},
                        ":target": {"S": target_status},
                        ":now": {"S": now},
                    },
                }
            }
        ]

        stock_update_expr = (
            "SET available_qty = available_qty + :qty, "
            "reserved_qty = reserved_qty - :qty, "
            "updated_at = :now, "
            "version = if_not_exists(version, :zero) + :one"
            if restore_available
            else "SET reserved_qty = reserved_qty - :qty, "
            "updated_at = :now, "
            "version = if_not_exists(version, :zero) + :one"
        )

        for item in existing["items"]:
            transact_items.append(
                {
                    "Update": {
                        "TableName": self._inventory_table,
                        "Key": {"sku": {"S": item["sku"]}},
                        "ConditionExpression": "reserved_qty >= :qty",
                        "UpdateExpression": stock_update_expr,
                        "ExpressionAttributeValues": {
                            ":qty": {"N": str(item["quantity"])},
                            ":now": {"S": now},
                            ":zero": {"N": "0"},
                            ":one": {"N": "1"},
                        },
                    }
                }
            )

        try:
            self._client.transact_write_items(TransactItems=transact_items)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            latest = self.get_reservation(reservation_id)
            if latest is None:
                raise ReservationNotFoundError(reservation_id) from exc
            if latest["status"] == target_status:
                return {"reservation_id": reservation_id, "status": target_status}
            if latest["status"] != "RESERVED":
                raise ReservationStateConflictError(
                    reservation_id, latest["status"], target_status
                ) from exc
            raise

        return {"reservation_id": reservation_id, "status": target_status}

    def _handle_reserve_cancellation(
        self,
        *,
        exc: ClientError,
        reservation_id: str,
        order_id: str,
        items: list[InventoryItem],
        idempotency_key: str,
    ) -> dict[str, Any]:
        reasons = exc.response.get("CancellationReasons", [])
        put_index = len(items)

        # Check reservation Put first so an idempotent retry does not report
        # insufficient stock if remaining stock was depleted by another order.
        if (
            len(reasons) > put_index
            and reasons[put_index].get("Code") == "ConditionalCheckFailed"
        ):
            return self._resolve_existing_reservation(
                reservation_id=reservation_id,
                order_id=order_id,
                items=items,
                idempotency_key=idempotency_key,
            )

        for idx, item in enumerate(items):
            if idx < len(reasons) and reasons[idx].get("Code") == "ConditionalCheckFailed":
                raise InsufficientInventoryError(item.sku) from exc

        existing = self.get_reservation(reservation_id)
        if existing is not None:
            return self._resolve_existing_reservation(
                reservation_id=reservation_id,
                order_id=order_id,
                items=items,
                idempotency_key=idempotency_key,
            )

        raise exc

    def _resolve_existing_reservation(
        self,
        *,
        reservation_id: str,
        order_id: str,
        items: list[InventoryItem],
        idempotency_key: str,
    ) -> dict[str, Any]:
        existing = self.get_reservation(reservation_id)
        if existing is None:
            raise IdempotencyConflictError()

        requested_items = [{"sku": item.sku, "quantity": item.quantity} for item in items]
        if (
            existing["idempotency_key"] != idempotency_key
            or existing["order_id"] != order_id
            or existing["items"] != requested_items
        ):
            raise IdempotencyConflictError(
                details={"reservation_id": reservation_id, "order_id": order_id}
            )

        if existing["status"] != "RESERVED":
            raise ReservationStateConflictError(
                reservation_id, existing["status"], "RESERVED"
            )

        return {
            "reservation_id": existing["reservation_id"],
            "status": existing["status"],
            "items": existing["items"],
        }

    @staticmethod
    def _serialize_item(item: InventoryItem) -> dict[str, Any]:
        return {
            "M": {
                "sku": {"S": item.sku},
                "quantity": {"N": str(item.quantity)},
            }
        }
