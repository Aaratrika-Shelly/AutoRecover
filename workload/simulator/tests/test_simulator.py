
import asyncio
import json

import httpx
import pytest

from workload.simulator import flash_sale_simulator as simulator


def test_aggregate_metrics():
    results = [
        {"status": 200, "latency_ms": 100},
        {"status": 201, "latency_ms": 200},
        {"status": 302, "latency_ms": 150},
        {"status": 400, "latency_ms": 300},
        {"status": 429, "latency_ms": 250},
        {"status": 503, "latency_ms": 400},
        {"status": 0, "latency_ms": 500},
    ]

    metrics = simulator.aggregate_metrics(results, total_time=2)

    assert metrics["success_rate_percent"] == 28.57
    assert metrics["requests_per_second"] == 3.5

    assert metrics["results"]["total_requests"] == 7
    assert metrics["results"]["accepted_requests_2xx"] == 2
    assert metrics["results"]["redirects_3xx"] == 1
    assert metrics["results"]["client_errors_4xx"] == 1
    assert metrics["results"]["throttled_requests_429"] == 1
    assert metrics["results"]["server_errors_5xx"] == 1
    assert metrics["results"]["network_errors"] == 1


def test_empty_metrics():
    metrics = simulator.aggregate_metrics([], total_time=0)

    assert metrics["success_rate_percent"] == 0
    assert metrics["requests_per_second"] == 0
    assert metrics["results"]["total_requests"] == 0
    assert metrics["results"]["p50_latency_ms"] == 0
    assert metrics["results"]["p95_latency_ms"] == 0


def test_cli_rejects_negative_requests(monkeypatch):
    with pytest.raises(SystemExit) as exc:
        simulator.main([
            "--scenario", "custom",
            "--requests", "-5",
            "--concurrency", "2",
        ])

    assert exc.value.code == 2


def test_cli_rejects_invalid_error_rate():
    with pytest.raises(SystemExit) as exc:
        simulator.main([
            "--scenario", "baseline",
            "--error-rate", "1.5",
        ])

    assert exc.value.code == 2


def test_cli_requires_api_key_for_faults(monkeypatch):
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)

    with pytest.raises(SystemExit) as exc:
        simulator.main([
            "--scenario", "baseline",
            "--fault-type", "LATENCY",
        ])

    assert exc.value.code == 2


def test_cli_rejects_unknown_fault_type():
    with pytest.raises(SystemExit) as exc:
        simulator.main([
            "--scenario", "baseline",
            "--fault-type", "INVALID",
        ])

    assert exc.value.code == 2


def test_cli_requires_custom_request_parameters():
    with pytest.raises(SystemExit) as exc:
        simulator.main(["--scenario", "custom"])

    assert exc.value.code == 2



def test_payload_variation_is_seeded():
    async def make_payloads(seed):
        import random

        captured_payloads = []

        def handler(request):
            captured_payloads.append(json.loads(request.content))
            return httpx.Response(200)

        transport = httpx.MockTransport(handler)
        rng = random.Random(seed)

        async with httpx.AsyncClient(transport=transport) as client:
            for _ in range(10):
                await simulator.send_checkout_request(
                    client,
                    "https://example.com/checkout",
                    "run-1",
                    rng,
                )

        return captured_payloads

    first = asyncio.run(make_payloads(42))
    second = asyncio.run(make_payloads(42))

    first_variations = [
        (p["items"][0]["sku"], p["items"][0]["quantity"])
        for p in first
    ]
    second_variations = [
        (p["items"][0]["sku"], p["items"][0]["quantity"])
        for p in second
    ]

    assert first_variations == second_variations
    assert all(sku in simulator.VALID_SKUS for sku, _ in first_variations)
    assert all(quantity in (1, 2) for _, quantity in first_variations)
    assert len(set(first_variations)) > 1



def test_activate_fault(monkeypatch):
    captured = {}

    def handler(request):
        captured["payload"] = json.loads(request.content)
        captured["api_key"] = request.headers["X-Admin-Api-Key"]

        return httpx.Response(
            200,
            json={"version": 7},
        )

    async def run():
        transport = httpx.MockTransport(handler)

        async with httpx.AsyncClient(transport=transport) as client:
            return await simulator.activate_fault(
                client,
                run_id="test-run",
                target="inventory-a",
                fault_type="LATENCY",
                delay_ms=3000,
                duration_seconds=60,
            )

    monkeypatch.setattr(simulator, "CONTROL_PLANE_API_URL", "https://mock.test/faults")
    monkeypatch.setattr(simulator, "ADMIN_API_KEY", "test-secret")

    result = asyncio.run(run())

    assert result is not None
    version, activated_at = result

    assert version == 7
    assert activated_at
    assert captured["api_key"] == "test-secret"
    assert captured["payload"]["run_id"] == "test-run"
    assert captured["payload"]["fault_type"] == "LATENCY"
    assert captured["payload"]["delay_ms"] == 3000
    assert "error_rate" not in captured["payload"]


def test_activate_error_rate_fault(monkeypatch):
    captured = {}

    def handler(request):
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"version": 8})

    async def run():
        transport = httpx.MockTransport(handler)

        async with httpx.AsyncClient(transport=transport) as client:
            return await simulator.activate_fault(
                client,
                run_id="test-run",
                target="inventory-b",
                fault_type="ERROR_RATE",
                error_rate=0.75,
            )

    monkeypatch.setattr(simulator, "CONTROL_PLANE_API_URL", "https://mock.test/faults")
    monkeypatch.setattr(simulator, "ADMIN_API_KEY", "test-secret")

    result = asyncio.run(run())

    assert result is not None
    assert result[0] == 8
    assert captured["payload"]["error_rate"] == 0.75
    assert "delay_ms" not in captured["payload"]


def test_activate_fault_failure(monkeypatch):
    def handler(request):
        return httpx.Response(503)

    async def run():
        transport = httpx.MockTransport(handler)

        async with httpx.AsyncClient(transport=transport) as client:
            return await simulator.activate_fault(
                client,
                "test-run",
                "inventory-a",
                "LATENCY",
            )

    monkeypatch.setattr(simulator, "CONTROL_PLANE_API_URL", "https://mock.test/faults")

    result = asyncio.run(run())

    assert result is None


def test_deactivate_fault(monkeypatch):
    captured = {}

    def handler(request):
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"status": "SUCCESS"})

    async def run():
        transport = httpx.MockTransport(handler)

        async with httpx.AsyncClient(transport=transport) as client:
            return await simulator.deactivate_fault(
                client,
                "test-run",
                "inventory-a",
                7,
            )

    monkeypatch.setattr(simulator, "CONTROL_PLANE_API_URL", "https://mock.test/faults")
    monkeypatch.setattr(simulator, "ADMIN_API_KEY", "test-secret")

    success, attempted_at = asyncio.run(run())

    assert success is True
    assert attempted_at
    assert captured["payload"]["run_id"] == "test-run"
    assert captured["payload"]["enabled"] is False
    assert captured["payload"]["version"] == 7


def test_deactivate_fault_conflict(monkeypatch):
    def handler(request):
        return httpx.Response(409)

    async def run():
        transport = httpx.MockTransport(handler)

        async with httpx.AsyncClient(transport=transport) as client:
            return await simulator.deactivate_fault(
                client,
                "test-run",
                "inventory-a",
                7,
            )

    monkeypatch.setattr(simulator, "CONTROL_PLANE_API_URL", "https://mock.test/faults")

    success, attempted_at = asyncio.run(run())

    assert success is False
    assert attempted_at
