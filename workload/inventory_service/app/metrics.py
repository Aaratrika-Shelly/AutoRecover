"""Zero-dependency CloudWatch Embedded Metric Format (EMF) emitter."""

import json
import sys
import time
from typing import Any, TextIO

WORKLOAD_METRICS_NAMESPACE = "AutoRecover/Workload"
_KNOWN_OPERATIONS = frozenset({"reserve", "release", "confirm", "health_check"})


def build_emf_payload(
    *,
    namespace: str,
    dimensions: dict[str, str],
    metrics: list[dict[str, Any]],
    values: dict[str, int | float],
    properties: dict[str, Any] | None = None,
    timestamp_ms: int | None = None,
) -> dict[str, Any]:
    """Construct an AWS CloudWatch EMF v1 JSON payload with high-resolution support."""
    ts = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
    payload: dict[str, Any] = {
        "_aws": {
            "Timestamp": ts,
            "CloudWatchMetrics": [
                {
                    "Namespace": namespace,
                    "Dimensions": [list(dimensions.keys())],
                    "Metrics": metrics,
                }
            ],
        },
        **dimensions,
        **values,
    }
    if properties:
        payload.update(properties)
    return payload


def emit_inventory_metrics(
    *,
    service_id: str,
    operation: str | None,
    duration_ms: float,
    status_code: int,
    error_code: str | None = None,
    request_id: str | None = None,
    stream: TextIO | None = None,
) -> dict[str, Any]:
    """Emit high-resolution (StorageResolution=1) EMF metrics to CloudWatch Logs."""
    safe_operation = operation if operation in _KNOWN_OPERATIONS else "unknown"
    is_server_error = 1 if status_code >= 500 else 0
    is_insufficient = 1 if error_code == "INSUFFICIENT_INVENTORY" else 0

    payload = build_emf_payload(
        namespace=WORKLOAD_METRICS_NAMESPACE,
        dimensions={"ServiceId": service_id, "Operation": safe_operation},
        metrics=[
            {
                "Name": "OperationLatencyMs",
                "Unit": "Milliseconds",
                "StorageResolution": 1,
            },
            {
                "Name": "OperationErrorCount",
                "Unit": "Count",
                "StorageResolution": 1,
            },
            {
                "Name": "InsufficientInventoryCount",
                "Unit": "Count",
                "StorageResolution": 1,
            },
            {
                "Name": "RequestCount",
                "Unit": "Count",
                "StorageResolution": 1,
            },
        ],
        values={
            "OperationLatencyMs": duration_ms,
            "OperationErrorCount": is_server_error,
            "InsufficientInventoryCount": is_insufficient,
            "RequestCount": 1,
        },
        properties={
            "status_code": status_code,
            **({"error_code": error_code} if error_code else {}),
            **({"request_id": request_id} if request_id else {}),
        },
    )

    target = stream or sys.stdout
    target.write(json.dumps(payload, default=str) + "\n")
    return payload
