
import json
import os

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.models import InventoryReservationResponse
from app.services import InventoryError, InventoryUnavailableError


class InventoryLambdaRouter:
    """
    Production adapter that invokes the Inventory Router Lambda.
    The router selects Inventory A or Inventory B dynamically.
    """

    def __init__(self, lambda_client=None, function_name=None):
        self.function_name = (
            function_name
            or os.getenv(
                "INVENTORY_ROUTER_FUNCTION",
                "autorecover-inventory-router"
            )
        )

        self.lambda_client = lambda_client or boto3.client(
            "lambda",
            region_name=os.getenv("AWS_REGION", "ap-south-1")
        )

    def _invoke(self, payload):

        try:
            response = self.lambda_client.invoke(
                FunctionName=self.function_name,
                InvocationType="RequestResponse",
                Payload=json.dumps(payload).encode("utf-8")
            )

            if response.get("FunctionError"):
                raise InventoryUnavailableError(
                    "Inventory Router Lambda execution failed."
                )

            result = json.loads(response["Payload"].read())

        except InventoryUnavailableError:
            raise

        except (BotoCoreError, ClientError, Exception) as error:
            raise InventoryUnavailableError(
                "Unable to invoke Inventory Router Lambda."
            ) from error

        status_code = result.get("status_code", 500)
        body = result.get("body", {})

        if status_code != 200:
            error_details = body.get("error", {})
            message = error_details.get(
                "message",
                "Inventory operation failed."
            )

            if status_code < 500:
                raise InventoryError(message)

            raise InventoryUnavailableError(message)

        return body

    def reserve_inventory(self, request):

        payload = {
            "operation": "reserve",
            "order_id": request.order_id,
            "items": [
                item.model_dump()
                for item in request.items
            ],
            "idempotency_key": request.idempotency_key
        }

        result = self._invoke(payload)

        return InventoryReservationResponse.model_validate(result)

    def release_reservation(self, reservation_id):

        payload = {
            "operation": "release",
            "reservation_id": reservation_id,
            "idempotency_key": f"release-{reservation_id}"
        }

        self._invoke(payload)

        return True
