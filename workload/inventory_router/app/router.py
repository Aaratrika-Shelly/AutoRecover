
import json
import boto3

from botocore.exceptions import BotoCoreError, ClientError

from app.config import Settings
from app.exceptions import (
    InvalidInventoryTargetError,
    CircuitBreakerOpenError,
    InventoryInvocationError
)


class DynamicInventoryRouter:

    VALID_TARGETS = {
        "inventory-a",
        "inventory-b"
    }

    def __init__(
        self, 
        repository,
        lambda_client=None,
        settings=None
    ):
        self.repository = repository
        self.settings = settings or Settings.from_env()

        self.lambda_client = lambda_client or boto3.client(
            "lambda",
            region_name=self.settings.aws_region
        )

    def route_request(self, payload):

        # Step 1: Fetch the latest routing configuration
        config = self.repository.get_routing_config()

        # Step 2: Identify the active inventory
        active_inventory = config.active_inventory

        # Step 3: Validate the target
        if active_inventory not in self.VALID_TARGETS:
            raise InvalidInventoryTargetError(
                f"Invalid active inventory: {active_inventory}"
            )

        # Step 4: Check the circuit breaker
        target = config.targets.get(active_inventory)

        if target is None:
            raise InvalidInventoryTargetError(
                f"Missing target configuration: {active_inventory}"
            )

        if target.circuit_breaker_state != "CLOSED":
            raise CircuitBreakerOpenError(
                f"Circuit breaker is not CLOSED for {active_inventory}"
            )

        # Step 5: Select the corresponding Lambda
        if active_inventory == "inventory-a":
            function_name = self.settings.inventory_a_function
        else:
            function_name = self.settings.inventory_b_function

        # Step 6: Invoke the inventory Lambda
        try:
            response = self.lambda_client.invoke(
                FunctionName=function_name,
                InvocationType="RequestResponse",
                Payload=json.dumps(payload).encode("utf-8")
            )

            if response.get("FunctionError"):
                raise InventoryInvocationError(
                    f"Inventory Lambda execution failed: "
                    f"{response['FunctionError']}"
                )

            response_payload = response["Payload"].read()

            return json.loads(response_payload)

        except InventoryInvocationError:
            raise

        except Exception as error:
            raise InventoryInvocationError(
                "Unable to invoke inventory Lambda."
            ) from error
