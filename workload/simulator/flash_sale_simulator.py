
import argparse
import asyncio
import json
import os
import random
import statistics
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx


WORKLOAD_API_URL = os.getenv(
    "WORKLOAD_API_URL",
    "https://api.workload.example.com/api/v1/checkout",
)

CONTROL_PLANE_API_URL = os.getenv(
    "CONTROL_PLANE_API_URL",
    "https://api.controlplane.example.com/api/v1/simulation/faults",
)

ADMIN_API_KEY = os.getenv("ADMIN_API_KEY")

VALID_FAULT_TYPES = ["LATENCY", "UNAVAILABLE", "ERROR_RATE"]
VALID_FAULT_TARGETS = ["inventory-a", "inventory-b"]
VALID_SKUS = ["SKU-123", "SKU-456"]


def utc_now() -> str:
    """Return the current UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


async def activate_fault(
    client: httpx.AsyncClient,
    run_id: str,
    target: str,
    fault_type: str,
    delay_ms: int = 3000,
    error_rate: float = 0.5,
    duration_seconds: int = 60,
) -> Optional[tuple[int, str]]:
    """Activate a fault and return its configuration version and timestamp."""

    headers = {
        "Content-Type": "application/json",
        "X-Admin-Api-Key": ADMIN_API_KEY or "",
    }

    payload = {
        "run_id": run_id,
        "target_service": target,
        "fault_type": fault_type,
        "enabled": True,
        "duration_seconds": duration_seconds,
    }

    if fault_type == "LATENCY":
        payload["delay_ms"] = delay_ms
    elif fault_type == "ERROR_RATE":
        payload["error_rate"] = error_rate

    print(f"Enabling {fault_type} fault on {target}...")

    try:
        response = await client.post(
            CONTROL_PLANE_API_URL,
            json=payload,
            headers=headers,
            timeout=5.0,
        )
        response.raise_for_status()

        version = response.json()["version"]
        activated_at = utc_now()

        print(f"Fault activated successfully (version {version}).")
        return version, activated_at

    except (httpx.HTTPError, KeyError, ValueError) as exc:
        print(f"Failed to activate fault: {exc}")
        return None


async def deactivate_fault(
    client: httpx.AsyncClient,
    run_id: str,
    target: str,
    version: int,
) -> tuple[bool, str]:
    """Attempt fault cleanup and return success status and attempt timestamp."""

    headers = {
        "Content-Type": "application/json",
        "X-Admin-Api-Key": ADMIN_API_KEY or "",
    }

    payload = {
        "run_id": run_id,
        "target_service": target,
        "enabled": False,
        "version": version,
    }

    print(f"Disabling fault on {target}...")

    try:
        response = await client.post(
            CONTROL_PLANE_API_URL,
            json=payload,
            headers=headers,
            timeout=5.0,
        )
        response.raise_for_status()

        print("Fault cleaned up successfully.")
        return True, utc_now()

    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 409:
            print("Cleanup conflict: fault configuration was modified.")
        else:
            print(f"Fault cleanup failed: HTTP {exc.response.status_code}")

    except httpx.HTTPError as exc:
        print(f"Fault cleanup communication error: {exc}")

    return False, utc_now()


async def send_checkout_request(
    client: httpx.AsyncClient,
    url: str,
    run_id: str,
    rng: random.Random,
) -> dict[str, Any]:
    """Send one checkout request with reproducible payload variation."""

    payload = {
        "customer_id": f"customer-{uuid.uuid4().hex[:6]}",
        "items": [
            {
                "sku": rng.choice(VALID_SKUS),
                "quantity": rng.randint(1, 2),
            }
        ],
        "idempotency_key": f"req-{uuid.uuid4().hex}",
    }

    start = time.perf_counter()

    try:
        response = await client.post(
            url,
            json=payload,
            headers={"X-Simulation-Run-ID": run_id},
            timeout=10.0,
        )

        return {
            "status": response.status_code,
            "latency_ms": (time.perf_counter() - start) * 1000,
        }

    except httpx.RequestError:
        return {
            "status": 0,
            "latency_ms": (time.perf_counter() - start) * 1000,
            "error": "NETWORK_ERROR",
        }

    except Exception as exc:
        return {
            "status": 0,
            "latency_ms": (time.perf_counter() - start) * 1000,
            "error": str(exc),
        }


def aggregate_metrics(
    results: list[dict[str, Any]],
    total_time: float,
) -> dict[str, Any]:
    """Aggregate response status and latency metrics."""

    latencies = [result["latency_ms"] for result in results]
    statuses = [result["status"] for result in results]

    accepted = sum(200 <= status < 300 for status in statuses)
    redirects = sum(300 <= status < 400 for status in statuses)
    client_errors = sum(
        400 <= status < 500 and status != 429 for status in statuses
    )
    throttled = sum(status == 429 for status in statuses)
    server_errors = sum(status >= 500 for status in statuses)
    network_errors = sum(status == 0 for status in statuses)

    p50 = statistics.median(latencies) if latencies else 0
    p95 = (
        statistics.quantiles(latencies, n=20)[18]
        if len(latencies) >= 20
        else max(latencies, default=0)
    )

    return {
        "success_rate_percent": (
            round(accepted / len(results) * 100, 2) if results else 0
        ),
        "requests_per_second": (
            round(len(results) / total_time, 2) if total_time > 0 else 0
        ),
        "results": {
            "total_requests": len(results),
            "accepted_requests_2xx": accepted,
            "redirects_3xx": redirects,
            "client_errors_4xx": client_errors,
            "throttled_requests_429": throttled,
            "server_errors_5xx": server_errors,
            "network_errors": network_errors,
            "p50_latency_ms": round(p50, 2),
            "p95_latency_ms": round(p95, 2),
        },
    }


async def run_scenario(
    url: str,
    total_requests: int,
    concurrency: int,
    scenario_name: str,
    fault_type: Optional[str],
    target: str,
    ramp_up_seconds: float,
    rate: float,
    duration: float,
    seed: int,
    error_rate: float,
    fault_duration: int,
    output: Optional[str],
) -> None:
    """Generate paced traffic, optionally inject a fault, and collect metrics."""

    run_id = uuid.uuid4().hex
    started_at = utc_now()
    rng = random.Random(seed)

    print(f"\nStarting scenario: {scenario_name}")
    print(f"Run ID: {run_id}")
    print(f"Target: {url}")
    print(f"Maximum requests: {total_requests}")
    print(f"Concurrency: {concurrency}")
    print(f"Target rate: {rate} requests/second")
    print(f"Duration: {duration} seconds")
    print(f"Ramp-up: {ramp_up_seconds} seconds")
    print(f"Random seed: {seed}")

    semaphore = asyncio.Semaphore(concurrency)

    async def bounded_request(
        client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        async with semaphore:
            return await send_checkout_request(client, url, run_id, rng)

    fault_version = None
    fault_activated_at = None
    fault_activated_monotonic = None
    fault_deactivation_attempted_at = None
    fault_deactivated_at = None
    fault_duration_seconds = None
    cleanup_success = None

    results: list[dict[str, Any]] = []
    total_time = 0.0
    aborted = False

    async with httpx.AsyncClient() as client:
        # Initialize before try so exception handling always has a valid value.
        start_time = time.perf_counter()

        try:
            if fault_type:
                activation = await activate_fault(
                    client,
                    run_id,
                    target,
                    fault_type,
                    error_rate=error_rate,
                    duration_seconds=fault_duration,
                )

                if activation is None:
                    print("Aborting simulation: fault activation failed.")
                    aborted = True
                else:
                    fault_version, fault_activated_at = activation
                    fault_activated_monotonic = time.perf_counter()

                    # Allow configuration propagation before generating traffic.
                    await asyncio.sleep(1)

            if not aborted:
                print("\nGenerating traffic...")
                start_time = time.perf_counter()
                deadline = start_time + duration

                tasks = []
                request_count = 0

                while (
                    request_count < total_requests
                    and time.perf_counter() < deadline
                ):
                    elapsed = time.perf_counter() - start_time

                    if ramp_up_seconds > 0:
                        ramp_fraction = min(
                            elapsed / ramp_up_seconds,
                            1.0,
                        )
                    else:
                        ramp_fraction = 1.0

                    # Start at 10% of target rate and ramp up to full rate.
                    current_rate = rate * (0.1 + 0.9 * ramp_fraction)

                    tasks.append(asyncio.create_task(bounded_request(client)))
                    request_count += 1

                    await asyncio.sleep(1.0 / current_rate)

                if tasks:
                    results = await asyncio.gather(
                        *tasks,
                        return_exceptions=False,
                    )

                total_time = time.perf_counter() - start_time

        except Exception as exc:
            print(f"Simulation interrupted: {exc}")
            total_time = time.perf_counter() - start_time

        finally:
            if fault_version is not None:
                cleanup_started = time.perf_counter()

                cleanup_success, fault_deactivation_attempted_at = (
                    await deactivate_fault(
                        client,
                        run_id,
                        target,
                        fault_version,
                    )
                )

                fault_deactivation_attempted_at = (
                    fault_deactivation_attempted_at
                )

                if cleanup_success:
                    fault_deactivated_at = fault_deactivation_attempted_at

                if fault_activated_monotonic is not None:
                    fault_duration_seconds = round(
                        cleanup_started - fault_activated_monotonic,
                        3,
                    )

    if aborted:
        return

    metrics = {
        "run_id": run_id,
        "scenario": scenario_name,
        "started_at": started_at,
        "ended_at": utc_now(),
        "configuration": {
            "target_url": url,
            "total_requests_requested": total_requests,
            "concurrency": concurrency,
            "rate_per_second": rate,
            "duration_seconds": duration,
            "ramp_up_seconds": ramp_up_seconds,
            "seed": seed,
            "fault_injection": {
                "enabled": bool(fault_type),
                "type": fault_type,
                "target": target if fault_type else None,
                "error_rate": error_rate if fault_type == "ERROR_RATE" else None,
                "fault_duration_configured_seconds": (
                    fault_duration if fault_type else None
                ),
            },
        },
        **aggregate_metrics(results, total_time),
        "fault_activated_at": fault_activated_at,
        "fault_deactivation_attempted_at": fault_deactivation_attempted_at,
        "fault_deactivated_at": fault_deactivated_at,
        "fault_duration_until_cleanup_attempt_seconds": fault_duration_seconds,
        "fault_cleanup_success": cleanup_success,
    }

    print("\n--- SIMULATION RESULTS ---")
    print(json.dumps(metrics, indent=2))

    filename = output or f"run_{scenario_name.lower()}_{run_id}.json"

    Path(filename).parent.mkdir(parents=True, exist_ok=True)

    with open(filename, "w", encoding="utf-8") as file:
        json.dump(metrics, file, indent=2)

    print(f"\nResults saved to {filename}")


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        description="AutoRecover Flash Sale Simulator"
    )

    parser.add_argument(
        "--url",
        default=WORKLOAD_API_URL,
        help="Target checkout API URL",
    )

    parser.add_argument(
        "--scenario",
        choices=["baseline", "flash_sale", "custom"],
        required=True,
    )

    parser.add_argument("--requests", type=int)
    parser.add_argument("--concurrency", type=int)
    parser.add_argument("--duration", type=float)
    parser.add_argument("--rate", type=float)
    parser.add_argument("--ramp-up", type=float)
    parser.add_argument("--seed", type=int, default=42)

    parser.add_argument(
        "--fault-type",
        choices=VALID_FAULT_TYPES,
    )

    parser.add_argument(
        "--fault-target",
        choices=VALID_FAULT_TARGETS,
        default="inventory-a",
    )

    parser.add_argument("--error-rate", type=float, default=0.5)
    parser.add_argument("--fault-duration", type=int, default=60)
    parser.add_argument("--output")

    args = parser.parse_args(argv)

    if args.fault_type and not os.getenv("ADMIN_API_KEY"):
        parser.error(
            "ADMIN_API_KEY environment variable must be set for fault injection."
        )

    if args.scenario == "custom":
        if args.requests is None or args.concurrency is None:
            parser.error(
                "--requests and --concurrency are required for custom scenarios."
            )

    default_requests = 100 if args.scenario == "flash_sale" else 20
    default_concurrency = 15 if args.scenario == "flash_sale" else 2
    default_rate = 15.0 if args.scenario == "flash_sale" else 2.0
    default_ramp = 0.0 if args.scenario == "flash_sale" else 2.0

    requests = (
        args.requests if args.requests is not None else default_requests
    )
    concurrency = (
        args.concurrency
        if args.concurrency is not None
        else default_concurrency
    )
    rate = args.rate if args.rate is not None else default_rate
    ramp_up = (
        args.ramp_up if args.ramp_up is not None else default_ramp
    )
    duration = (
        args.duration
        if args.duration is not None
        else requests / rate
    )

    if requests <= 0 or concurrency <= 0:
        parser.error("Requests and concurrency must be strictly positive integers.")

    if rate <= 0 or duration <= 0:
        parser.error("--rate and --duration must be strictly positive.")

    if ramp_up < 0:
        parser.error("--ramp-up cannot be negative.")

    if not 0 < args.error_rate <= 1:
        parser.error("--error-rate must be greater than 0 and at most 1.")

    if args.fault_duration <= 0:
        parser.error("--fault-duration must be strictly positive.")

    scenario_names = {
        "baseline": "BASELINE",
        "flash_sale": "AUTORECOVER_SURGE",
        "custom": "CUSTOM",
    }

    asyncio.run(
        run_scenario(
            url=args.url,
            total_requests=requests,
            concurrency=concurrency,
            scenario_name=scenario_names[args.scenario],
            fault_type=args.fault_type,
            target=args.fault_target,
            ramp_up_seconds=ramp_up,
            rate=rate,
            duration=duration,
            seed=args.seed,
            error_rate=args.error_rate,
            fault_duration=args.fault_duration,
            output=args.output,
        )
    )


if __name__ == "__main__":
    main()
