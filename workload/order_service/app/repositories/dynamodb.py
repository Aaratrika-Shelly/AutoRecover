
import os
import time
from datetime import datetime, timezone
from typing import Optional

import boto3
from botocore.exceptions import ClientError

from app.repositories.base import OrderRepository


class DynamoDBOrderRepository(OrderRepository):
    """
    Production DynamoDB repository for orders and checkout idempotency.
    """

    def __init__(
        self,
        dynamodb_resource=None,
        orders_table_name=None,
        idempotency_table_name=None,
    ):
        self.dynamodb = dynamodb_resource or boto3.resource(
            "dynamodb",
            region_name=os.getenv("AWS_REGION", "ap-south-1"),
        )

        self.orders_table = self.dynamodb.Table(
            orders_table_name
            or os.getenv("ORDERS_TABLE", "autorecover-orders")
        )

        self.idempotency_table = self.dynamodb.Table(
            idempotency_table_name
            or os.getenv(
                "IDEMPOTENCY_TABLE",
                "autorecover-idempotency",
            )
        )

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _lookup_key(customer_id, idempotency_key):
        return f"{customer_id}#{idempotency_key}"

    def get_order(self, order_id: str) -> Optional[dict]:
        response = self.orders_table.get_item(
            Key={"order_id": order_id},
            ConsistentRead=True,
        )
        return response.get("Item")

    def get_order_by_idempotency_key(
        self,
        customer_id: str,
        idempotency_key: str,
    ) -> Optional[dict]:

        response = self.idempotency_table.get_item(
            Key={
                "idempotency_lookup": self._lookup_key(
                    customer_id,
                    idempotency_key,
                )
            },
            ConsistentRead=True,
        )

        record = response.get("Item")

        if not record:
            return None

        order_id = record.get("order_id")

        if order_id:
            order = self.get_order(order_id)
            if order:
                order["request_hash"] = record.get("request_hash")
                order["idempotency_status"] = record.get("status")
                return order

        return {
            **record,
            "idempotency_status": record.get("status"),
        }

    def claim_idempotency(
        self,
        customer_id: str,
        idempotency_key: str,
        request_hash: str,
        order_id: str,
    ) -> bool:

        now = self._now()

        lookup_key = self._lookup_key(
            customer_id,
            idempotency_key,
        )

        item = {
            "idempotency_lookup": lookup_key,
            "request_hash": request_hash,
            "order_id": order_id,
            "status": "IN_PROGRESS",
            "created_at": now,
            "updated_at": now,
            "ttl": int(time.time()) + (24 * 60 * 60),
        }

        try:
            self.idempotency_table.put_item(
                Item=item,
                ConditionExpression=(
                    "attribute_not_exists(idempotency_lookup) "
                    "OR (#status = :failed AND request_hash = :request_hash)"
                ),
                ExpressionAttributeNames={
                    "#status": "status",
                },
                ExpressionAttributeValues={
                    ":failed": "FAILED",
                    ":request_hash": request_hash,
                },
            )

            return True

        except ClientError as error:

            if (
                error.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                return False

            raise

    def save_order(self, order: dict) -> dict:
        """
        Persist the order and mark its idempotency record completed.
        """

        now = self._now()

        stored_order = {
            **order,
            "created_at": order.get("created_at", now),
            "updated_at": now,
        }

        self.orders_table.put_item(
            Item=stored_order,
            ConditionExpression="attribute_not_exists(order_id)",
        )

        self.idempotency_table.update_item(
            Key={
                "idempotency_lookup": self._lookup_key(
                    order["customer_id"],
                    order["idempotency_key"],
                )
            },
            UpdateExpression=(
                "SET #status = :status, updated_at = :updated_at"
            ),
            ConditionExpression=(
                "attribute_exists(idempotency_lookup)"
            ),
            ExpressionAttributeNames={
                "#status": "status",
            },
            ExpressionAttributeValues={
                ":status": "COMPLETED",
                ":updated_at": now,
            },
        )

        return stored_order

    def mark_idempotency_failed(
        self,
        customer_id: str,
        idempotency_key: str,
    ):
        self.idempotency_table.update_item(
            Key={
                "idempotency_lookup": self._lookup_key(
                    customer_id,
                    idempotency_key,
                )
            },
            UpdateExpression=(
                "SET #status = :status, updated_at = :updated_at"
            ),
            ExpressionAttributeNames={
                "#status": "status",
            },
            ExpressionAttributeValues={
                ":status": "FAILED",
                ":updated_at": self._now(),
            },
            ConditionExpression="attribute_exists(idempotency_lookup)",
        )
