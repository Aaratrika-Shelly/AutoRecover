"""Tests for CloudWatch EMF high-resolution metric emission in inventory_service."""

import json

from app.handler import lambda_handler
from app.metrics import WORKLOAD_METRICS_NAMESPACE


def test_handler_emits_valid_high_res_emf_on_success(
    service_a, lambda_context, capsys
) -> None:
    res = lambda_handler(
        {
            "operation": "reserve",
            "order_id": "order-emf-1",
            "items": [{"sku": "SKU-123", "quantity": 1}],
            "idempotency_key": "order-emf-1-res",
        },
        lambda_context,
        service=service_a,
    )
    assert res["status_code"] == 200

    stdout_lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(stdout_lines) == 1
    emf = json.loads(stdout_lines[0])

    cw = emf["_aws"]["CloudWatchMetrics"][0]
    assert cw["Namespace"] == WORKLOAD_METRICS_NAMESPACE
    assert cw["Dimensions"] == [["ServiceId", "Operation"]]
    assert all(m["StorageResolution"] == 1 for m in cw["Metrics"])
    assert emf["ServiceId"] == "inventory-a"
    assert emf["Operation"] == "reserve"
    assert emf["RequestCount"] == 1
    assert emf["OperationErrorCount"] == 0
    assert emf["InsufficientInventoryCount"] == 0
    assert emf["OperationLatencyMs"] >= 0


def test_handler_emits_insufficient_inventory_metric(
    service_a, lambda_context, capsys
) -> None:
    res = lambda_handler(
        {
            "operation": "reserve",
            "order_id": "order-emf-2",
            "items": [{"sku": "SKU-EMPTY", "quantity": 1}],
            "idempotency_key": "order-emf-2-res",
        },
        lambda_context,
        service=service_a,
    )
    assert res["status_code"] == 409

    emf = json.loads(capsys.readouterr().out.strip())
    assert emf["InsufficientInventoryCount"] == 1
    assert emf["OperationErrorCount"] == 0
    assert emf["status_code"] == 409


def test_handler_marks_unexpected_500_in_emf(
    service_a, lambda_context, capsys, monkeypatch
) -> None:
    def boom(_req):
        raise RuntimeError("simulated dynamodb failure")

    monkeypatch.setattr(service_a, "reserve", boom)
    res = lambda_handler(
        {
            "operation": "reserve",
            "order_id": "order-emf-3",
            "items": [{"sku": "SKU-123", "quantity": 1}],
            "idempotency_key": "order-emf-3-res",
        },
        lambda_context,
        service=service_a,
    )
    assert res["status_code"] == 500

    emf = json.loads(capsys.readouterr().out.strip())
    assert emf["OperationErrorCount"] == 1
    assert emf["status_code"] == 500
    assert emf["error_code"] == "INTERNAL_SERVER_ERROR"
