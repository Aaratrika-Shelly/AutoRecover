
import boto3

from botocore.exceptions import BotoCoreError, ClientError

from app.config import Settings
from app.models import RoutingConfig
from app.exceptions import (
    RoutingConfigNotFoundError,
    RoutingConfigReadError
)


class RoutingRepository:

    def __init__(self, dynamodb_resource=None, settings=None):
        self.settings = settings or Settings.from_env()

        self.dynamodb = dynamodb_resource or boto3.resource(
            "dynamodb",
            region_name=self.settings.aws_region
        )

        self.table = self.dynamodb.Table(
            self.settings.routing_table
        )

    def get_routing_config(self):

        try:
            response = self.table.get_item(
                Key={"config_id": "inventory-routing"},
                ConsistentRead=True
            )

            item = response.get("Item")

            if not item:
                raise RoutingConfigNotFoundError(
                    "Inventory routing configuration was not found."
                )

            return RoutingConfig.from_dict(item)

        except RoutingConfigNotFoundError:
            raise

        except (BotoCoreError, ClientError) as error:
            raise RoutingConfigReadError(
                "Unable to read inventory routing configuration."
            ) from error
