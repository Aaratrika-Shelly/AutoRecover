"""DynamoDB repository for conditional order state transitions."""

from typing import Any

import boto3
from botocore.exceptions import ClientError

from app.exceptions import OrderNotFoundError, OrderStateConflictError
from app.models import PaymentOutcomeStatus, utc_now_iso


class DynamoDBOrderRepository:
    """Conditional DynamoDB access layer for autorecover-orders."""

    def __init__(
        self,
        *,
        orders_table: str,
        dynamodb_client: Any | None = None,
    ) -> None:
        self._orders_table = orders_table
        self._client = dynamodb_client or boto3.client("dynamodb")

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        """Read an order record with strong consistency."""
        response = self._client.get_item(
            TableName=self._orders_table,
            Key={"order_id": {"S": order_id}},
            ConsistentRead=True,
        )
        raw = response.get("Item")
        if not raw:
            return None
        return self._deserialize_order(raw)

    def transition_from_pending(
        self,
        *,
        order_id: str,
        target_status: PaymentOutcomeStatus,
    ) -> dict[str, Any]:
        """Conditionally transition an order from PENDING_PAYMENT to PAID or PAYMENT_FAILED.

        Returns a dict describing the committed status and whether this call
        performed the transition (`transitioned=True`) or observed an already
        existing non-pending state (`transitioned=False`).
        """
        now = utc_now_iso()
        try:
            response = self._client.update_item(
                TableName=self._orders_table,
                Key={"order_id": {"S": order_id}},
                ConditionExpression="attribute_exists(order_id) AND #s = :pending",
                UpdateExpression=(
                    "SET #s = :target, "
                    "payment_outcome = :target, "
                    "updated_at = :now"
                ),
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":pending": {"S": "PENDING_PAYMENT"},
                    ":target": {"S": target_status},
                    ":now": {"S": now},
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            latest = self.get_order(order_id)
            if latest is None:
                raise OrderNotFoundError(order_id) from exc
            return {
                "order": latest,
                "transitioned": False,
            }

        return {
            "order": self._deserialize_order(response["Attributes"]),
            "transitioned": True,
        }

    def mark_compensation_pending(
        self,
        *,
        order_id: str,
        payment_outcome: PaymentOutcomeStatus,
        error_message: str,
    ) -> dict[str, Any]:
        """Record a reservation confirm/release failure without losing payment_outcome.

        Only transitions from the matching payment_outcome or COMPENSATION_PENDING
        so a concurrent request can never flip PAID <-> PAYMENT_FAILED or overwrite
        a CANCELLED order.
        """
        now = utc_now_iso()
        sanitized_error = error_message[:500]
        try:
            response = self._client.update_item(
                TableName=self._orders_table,
                Key={"order_id": {"S": order_id}},
                ConditionExpression=(
                    "attribute_exists(order_id) AND "
                    "(#s = :outcome OR (#s = :comp_pending AND "
                    "(attribute_not_exists(payment_outcome) OR payment_outcome = :outcome)))"
                ),
                UpdateExpression=(
                    "SET #s = :comp_pending, "
                    "payment_outcome = :outcome, "
                    "compensation_error = :err, "
                    "updated_at = :now"
                ),
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":outcome": {"S": payment_outcome},
                    ":comp_pending": {"S": "COMPENSATION_PENDING"},
                    ":err": {"S": sanitized_error},
                    ":now": {"S": now},
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            latest = self.get_order(order_id)
            if latest is None:
                raise OrderNotFoundError(order_id) from exc
            raise OrderStateConflictError(
                order_id, latest["status"], "COMPENSATION_PENDING"
            ) from exc

        return self._deserialize_order(response["Attributes"])

    def resolve_compensation_pending(
        self,
        *,
        order_id: str,
        payment_outcome: PaymentOutcomeStatus,
    ) -> dict[str, Any]:
        """Restore order status to its preserved payment_outcome after retry succeeds."""
        now = utc_now_iso()
        try:
            response = self._client.update_item(
                TableName=self._orders_table,
                Key={"order_id": {"S": order_id}},
                ConditionExpression=(
                    "attribute_exists(order_id) AND "
                    "(#s = :comp_pending AND payment_outcome = :outcome)"
                ),
                UpdateExpression=(
                    "SET #s = :outcome, "
                    "compensation_error = :null_val, "
                    "updated_at = :now"
                ),
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":comp_pending": {"S": "COMPENSATION_PENDING"},
                    ":outcome": {"S": payment_outcome},
                    ":null_val": {"NULL": True},
                    ":now": {"S": now},
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            latest = self.get_order(order_id)
            if latest is None:
                raise OrderNotFoundError(order_id) from exc
            if latest["status"] == payment_outcome:
                return latest
            raise OrderStateConflictError(
                order_id, latest["status"], payment_outcome
            ) from exc

        return self._deserialize_order(response["Attributes"])

    @staticmethod
    def _deserialize_order(raw: dict[str, Any]) -> dict[str, Any]:
        comp_error_attr = raw.get("compensation_error")
        if comp_error_attr and "S" in comp_error_attr:
            comp_error: str | None = comp_error_attr["S"]
        else:
            comp_error = None

        items_attr = raw.get("items", {}).get("L", [])
        items = [
            {
                "sku": entry["M"]["sku"]["S"],
                "quantity": int(entry["M"]["quantity"]["N"]),
            }
            for entry in items_attr
        ]
        return {
            "order_id": raw["order_id"]["S"],
            "customer_id": raw["customer_id"]["S"],
            "items": items,
            "reservation_id": raw["reservation_id"]["S"],
            "status": raw["status"]["S"],
            "idempotency_key": raw["idempotency_key"]["S"],
            "payment_outcome": raw.get("payment_outcome", {}).get("S"),
            "compensation_error": comp_error,
            "created_at": raw["created_at"]["S"],
            "updated_at": raw["updated_at"]["S"],
        }
