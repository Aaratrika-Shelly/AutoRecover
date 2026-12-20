"""DynamoDB access isolated from router business logic."""

from typing import Any
import boto3


class RoutingConfigRepository:
    def __init__(self, table_name: str, dynamodb_client: Any | None = None) -> None:
        self.table_name = table_name
        self.client = dynamodb_client or boto3.resource("dynamodb").Table(table_name)

    def get_routing_config(self) -> dict[str, Any] | None:
        response = self.client.get_item(
            Key={"config_id": "inventory-routing"},
            ConsistentRead=True,
        )
        return response.get("Item")
