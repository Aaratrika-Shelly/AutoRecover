"""DynamoDB repository for reading active inventory routing configuration."""

from __future__ import annotations

from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError

from app.config import DependencyGraphSettings
from app.exceptions import RoutingConfigNotFoundError, RoutingConfigReadError
from app.models import RoutingConfig


class RoutingConfigRepository:
    """Reads shared inventory routing configuration with strong consistency."""

    def __init__(
        self,
        dynamodb_resource: Any | None = None,
        settings: DependencyGraphSettings | None = None,
    ) -> None:
        self.settings = settings or DependencyGraphSettings.from_env()
        self.dynamodb = dynamodb_resource or boto3.resource(
            "dynamodb",
            region_name=self.settings.aws_region,
        )
        self.table = self.dynamodb.Table(self.settings.routing_table)

    def get_routing_config(self) -> RoutingConfig:
        """Fetch the active inventory routing record using ConsistentRead=True."""
        try:
            response = self.table.get_item(
                Key={"config_id": self.settings.routing_config_id},
                ConsistentRead=True,
            )
        except (BotoCoreError, ClientError) as exc:
            raise RoutingConfigReadError(
                "Unable to read inventory routing configuration from DynamoDB."
            ) from exc

        item = response.get("Item")
        if not item:
            raise RoutingConfigNotFoundError(
                f"Routing configuration '{self.settings.routing_config_id}' was not found."
            )

        try:
            return RoutingConfig.model_validate(item)
        except ValidationError as exc:
            raise RoutingConfigReadError(
                f"Invalid routing configuration payload in DynamoDB: {exc}"
            ) from exc
