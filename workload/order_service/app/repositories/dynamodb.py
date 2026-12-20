import os
import time
from datetime import datetime, timezone
from typing import Optional

import boto3
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from app.repositories.base import OrderRepository


class DynamoDBOrderRepository(OrderRepository):
    """
    Production DynamoDB repository for orders and checkout idempotency.

    Order persistence and idempotency completion are atomic.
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

        self.orders_table_name = (
            orders_table_name
            or os.getenv("ORDERS_TABLE", "autorecover-orders")
        )

        self.idempotency_table_name = (
            idempotency_table_name
            or os.getenv(
                "IDEMPOTENCY_TABLE",
                "autorecover-idempotency",
            )
        )

        self.orders_table = self.dynamodb.Table(
            self.orders_table_name
        )

        self.idempotency_table = self.dynamodb.Table(
            self.idempotency_table_name
        )

        self.dynamodb_client = self.dynamodb.meta.client
        self.serializer = TypeSerializer()

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _lookup_key(customer_id, idempotency_key):
        return f"{customer_id}#{idempotency_key}"

    def _serialize_item(self, item):
        return {
            key: self.serializer.serialize(value)
            for key, value in item.items()
        }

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

        item = {
            "idempotency_lookup": self._lookup_key(
                customer_id,
                idempotency_key,
            ),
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
        Atomically save the order and complete its idempotency record.
        """

        now = self._now()

        stored_order = {
            **order,
            "created_at": order.get("created_at", now),
            "updated_at": now,
        }

        lookup_key = self._lookup_key(
            order["customer_id"],
            order["idempotency_key"],
        )

        self.dynamodb_client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": self.orders_table_name,
                        "Item": self._serialize_item(stored_order),
                        "ConditionExpression": (
                            "attribute_not_exists(order_id)"
                        ),
                    }
                },
                {
                    "Update": {
                        "TableName": self.idempotency_table_name,
                        "Key": self._serialize_item({
                            "idempotency_lookup": lookup_key,
                        }),
                        "UpdateExpression": (
                            "SET #status = :completed, "
                            "updated_at = :updated_at"
                        ),
                        "ConditionExpression": (
                            "attribute_exists(idempotency_lookup) "
                            "AND #status = :in_progress "
                            "AND order_id = :order_id"
                        ),
                        "ExpressionAttributeNames": {
                            "#status": "status",
                        },
                        "ExpressionAttributeValues": {
                            ":completed": self.serializer.serialize(
                                "COMPLETED"
                            ),
                            ":in_progress": self.serializer.serialize(
                                "IN_PROGRESS"
                            ),
                            ":order_id": self.serializer.serialize(
                                order["order_id"]
                            ),
                            ":updated_at": self.serializer.serialize(now),
                        },
                    }
                },
            ]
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
