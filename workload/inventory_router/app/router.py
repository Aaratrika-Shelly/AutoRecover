"""Dynamic routing business logic."""

import json
from typing import Any
import boto3

from app.exceptions import RouterError


class InventoryRouter:
    SUPPORTED_TARGETS = {"inventory-a", "inventory-b"}

    def __init__(
        self,
        repository: Any,
        lambda_client: Any | None = None,
        inventory_a_function: str = "autorecover-inventory-a",
        inventory_b_function: str = "autorecover-inventory-b",
    ) -> None:
        self.repository = repository
        self.lambda_client = lambda_client or boto3.client("lambda")
        self.function_names = {
            "inventory-a": inventory_a_function,
            "inventory-b": inventory_b_function,
        }

    def route(self, request_payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(request_payload, dict):
            raise RouterError("BAD_REQUEST", "Request payload must be a JSON object", 400,
                              failure_category="invalid_request")

        try:
            config = self.repository.get_routing_config()
        except Exception:
            raise RouterError("SERVICE_UNAVAILABLE", "Routing configuration is unavailable", 503,
                              failure_category="dynamodb_read_failure")

        if config is None:
            raise RouterError("SERVICE_UNAVAILABLE", "Routing configuration is missing", 503,
                              failure_category="missing_routing_config")

        active = config.get("active_inventory")
        if not isinstance(active, str) or not active:
            raise RouterError("INVALID_ROUTING_CONFIG", "Active inventory is missing", 503,
                              failure_category="missing_active_inventory")
        if active not in self.SUPPORTED_TARGETS:
            raise RouterError("INVALID_ROUTING_CONFIG", "Active inventory is unsupported", 503,
                              {"active_inventory": active}, "invalid_active_inventory")

        targets = config.get("targets")
        if not isinstance(targets, dict):
            raise RouterError("INVALID_ROUTING_CONFIG", "Target configuration is missing or malformed", 503,
                              failure_category="invalid_target_config")
        target = targets.get(active)
        if not isinstance(target, dict):
            raise RouterError("INVALID_ROUTING_CONFIG", "Active target configuration is missing", 503,
                              {"active_inventory": active}, "missing_target_config")

        breaker = target.get("circuit_breaker_state")
        if breaker not in {"CLOSED", "OPEN", "HALF_OPEN"}:
            raise RouterError("INVALID_ROUTING_CONFIG", "Active target circuit breaker state is invalid", 503,
                              {"active_inventory": active}, "invalid_target_config")
        if breaker == "OPEN":
            raise RouterError("SERVICE_UNAVAILABLE", "Active inventory circuit breaker is open", 503,
                              {"active_inventory": active}, "circuit_breaker_open")

        # HALF_OPEN is intentionally not given a failover or health-check semantic.
        # The router forwards only the configured active target for CLOSED/HALF_OPEN.
        try:
            response = self.lambda_client.invoke(
                FunctionName=self.function_names[active],
                InvocationType="RequestResponse",
                Payload=json.dumps(request_payload).encode("utf-8"),
            )
        except Exception:
            raise RouterError("SERVICE_UNAVAILABLE", "Inventory target invocation failed", 503,
                              {"active_inventory": active}, "lambda_invocation_failure")

        if response.get("FunctionError"):
            raise RouterError("SERVICE_UNAVAILABLE", "Inventory target returned a function error", 503,
                              {"active_inventory": active}, "lambda_function_error")

        raw_payload = response.get("Payload")
        if raw_payload is None:
            raise RouterError("INTERNAL_SERVER_ERROR", "Inventory target returned no response payload", 500,
                              {"active_inventory": active}, "missing_downstream_payload")
        try:
            payload = raw_payload.read()
            if isinstance(payload, bytes):
                payload = payload.decode("utf-8")
            downstream = json.loads(payload)
        except Exception:
            raise RouterError("INTERNAL_SERVER_ERROR", "Inventory target returned malformed response payload", 500,
                              {"active_inventory": active}, "malformed_downstream_payload")

        if not isinstance(downstream, dict) or "status_code" not in downstream or "body" not in downstream:
            raise RouterError("INTERNAL_SERVER_ERROR", "Inventory target returned an invalid response structure", 500,
                              {"active_inventory": active}, "invalid_downstream_response")
        status_code = downstream.get("status_code")
        body = downstream.get("body")
        if not isinstance(status_code, int) or not isinstance(body, dict):
            raise RouterError("INTERNAL_SERVER_ERROR", "Inventory target returned an invalid response structure", 500,
                              {"active_inventory": active}, "invalid_downstream_response")

        return downstream
