import asyncio
import httpx
import time
import uuid
import argparse
import json
import statistics
import os
from datetime import datetime, timezone
from typing import Dict, Any, Optional

CONTROL_PLANE_API_URL = os.getenv("CONTROL_PLANE_API_URL", "https://api.controlplane.example.com/api/v1/simulation/faults")
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY")

async def activate_fault(client: httpx.AsyncClient, run_id: str, target: str, fault_type: str, delay_ms: int = 3000) -> Optional[int]:
    """Securely calls the Control Plane to enable a fault and returns the configuration version."""
    headers = {"Content-Type": "application/json", "X-Admin-Api-Key": ADMIN_API_KEY}
    payload = {
        "run_id": run_id,
        "target_service": target,
        "fault_type": fault_type,
        "enabled": True,
        "delay_ms": delay_ms,
        "duration_seconds": 60 
    }
    
    print(f"🔧 ENABLING fault '{fault_type}' on '{target}'...")
    try:
        response = await client.post(CONTROL_PLANE_API_URL, json=payload, headers=headers, timeout=5.0)
        response.raise_for_status()
        version = response.json()["version"] 
        print("✅ Fault activated successfully.")
        return version
    except Exception as e:
        print(f"❌ Failed to activate fault: {str(e)}")
        return None

async def deactivate_fault(client: httpx.AsyncClient, run_id: str, target: str, version: int) -> bool:
    """Safely cleans up the fault using the assigned version."""
    headers = {"Content-Type": "application/json", "X-Admin-Api-Key": ADMIN_API_KEY}
    payload = {
        "run_id": run_id,
        "target_service": target,
        "enabled": False,
        "version": version
    }
    
    print(f"🧹 DISABLING fault on '{target}'...")
    try:
        response = await client.post(CONTROL_PLANE_API_URL, json=payload, headers=headers, timeout=5.0)
        response.raise_for_status()
        print("✅ Fault cleaned up successfully.")
        return True
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 409:
            print(f"⚠️ Cleanup Conflict: Fault state was already modified (Run ID: {run_id}).")
        else:
            print(f"❌ Failed to clean up fault: HTTP {e.response.status_code}")
        return False
    except Exception as e:
        print(f"❌ Failed to communicate with Control Plane for cleanup: {str(e)}")
        return False

async def send_checkout_request(client: httpx.AsyncClient, url: str) -> Dict[str, Any]:
    """Sends a single normal checkout request to the public workload endpoint."""
    payload = {
        "customer_id": f"customer-{uuid.uuid4().hex[:6]}",
        "items": [{"sku": "SKU-123", "quantity": 1}],
        "idempotency_key": f"req-{uuid.uuid4().hex}"
    }
    
    start_time = time.perf_counter()
    try:
        response = await client.post(url, json=payload, timeout=10.0)
        return {"status": response.status_code, "latency_ms": (time.perf_counter() - start_time) * 1000}
    except httpx.RequestError:
        return {"status": 0, "latency_ms": (time.perf_counter() - start_time) * 1000, "error": "NETWORK_ERROR"}
    except Exception as e:
        return {"status": 0, "latency_ms": (time.perf_counter() - start_time) * 1000, "error": str(e)}

async def run_scenario(url: str, total_requests: int, concurrency: int, scenario_name: str, fault_type: Optional[str], target: str):
    """Runs the traffic generation and calculates strict metrics."""
    run_id = uuid.uuid4().hex
    started_at = datetime.now(timezone.utc).isoformat()
    
    print(f"\n🚀 Starting Scenario: {scenario_name} (Run ID: {run_id})")
    print(f"Target: {url}")
    print(f"Requests: {total_requests} | Concurrency: {concurrency}")
    
    semaphore = asyncio.Semaphore(concurrency)
    
    async def bound_request(client: httpx.AsyncClient):
        async with semaphore:
            return await send_checkout_request(client, url)

    fault_version = None
    cleanup_success = True
    results = []
    total_time = 0.0

    async with httpx.AsyncClient() as client:
        try:
            if fault_type:
                fault_version = await activate_fault(client, run_id, target, fault_type)
                if fault_version is None:
                    print("⚠️ Aborting simulation due to Control Plane failure.")
                    return
                await asyncio.sleep(1) # Allow DynamoDB cache to update
            
            print("🚦 Generating traffic...")
            start_time = time.perf_counter()
            tasks = [bound_request(client) for _ in range(total_requests)]
            results = await asyncio.gather(*tasks)
            total_time = time.perf_counter() - start_time

        except Exception as e:
            print(f"🚨 Simulation interrupted: {str(e)}")
            total_time = time.perf_counter() - start_time

        finally:
            if fault_version is not None:
                cleanup_success = await deactivate_fault(client, run_id, target, fault_version)

    if not results:
        print("⚠️ No results gathered. Exiting.")
        return

    # Process Metrics
    latencies = [r["latency_ms"] for r in results]
    statuses = [r["status"] for r in results]
    
    accepted_requests = sum(1 for s in statuses if 200 <= s < 300)
    redirects_3xx = sum(1 for s in statuses if 300 <= s < 400)
    client_errors = sum(1 for s in statuses if 400 <= s < 500 and s != 429)
    throttled_requests = sum(1 for s in statuses if s == 429)
    server_errors = sum(1 for s in statuses if s >= 500)
    network_errors = sum(1 for s in statuses if s == 0)

    p50 = statistics.median(latencies) if latencies else 0
    p95 = statistics.quantiles(latencies, n=20)[18] if len(latencies) >= 20 else max(latencies, default=0)
    requests_per_second = len(results) / total_time if total_time > 0 else 0

    metrics = {
        "run_id": run_id,
        "scenario": scenario_name,
        "started_at": started_at,
        "ended_at": datetime.now(timezone.utc).isoformat(),
        "configuration": {
            "target_url": url,
            "total_requests": total_requests,
            "concurrency": concurrency,
            "fault_injection": {
                "enabled": bool(fault_type),
                "type": fault_type,
                "target": target
            }
        },
        "success_rate_percent": round(accepted_requests / len(results) * 100, 2) if results else 0,
        "requests_per_second": round(requests_per_second, 2),
        "fault_cleanup_success": cleanup_success if fault_version is not None else None,
        "results": {
            "accepted_requests_2xx": accepted_requests,
            "redirects_3xx": redirects_3xx,
            "client_errors_4xx": client_errors,
            "throttled_requests_429": throttled_requests,
            "server_errors_5xx": server_errors,
            "network_errors": network_errors,
            "p50_latency_ms": round(p50, 2),
            "p95_latency_ms": round(p95, 2)
        }
    }

    print("\n📊 --- SIMULATION RESULTS ---")
    print(json.dumps(metrics, indent=2))
    
    filename = f"run_{scenario_name.lower()}_{run_id}.json"
    with open(filename, "w") as f:
        json.dump(metrics, f, indent=2)
    print(f"\n💾 Results saved to {filename}")

def main():
    parser = argparse.ArgumentParser(description="AutoRecover Flash Sale Simulator")
    parser.add_argument("--url", default=os.getenv("WORKLOAD_API_URL", "https://api.workload.example.com/api/v1/checkout"), help="Target API URL")
    parser.add_argument("--scenario", choices=["baseline", "flash_sale", "custom"], required=True)
    parser.add_argument("--requests", type=int, help="Total number of requests")
    parser.add_argument("--concurrency", type=int, help="Number of concurrent requests")
    parser.add_argument("--fault-type", type=str, choices=["LATENCY", "UNAVAILABLE"], help="Type of fault to inject")
    parser.add_argument("--fault-target", type=str, choices=["inventory-a", "inventory-b"], default="inventory-a")
    
    args = parser.parse_args()

    if args.fault_type and not ADMIN_API_KEY:
        parser.error("ADMIN_API_KEY environment variable must be set for fault injection.")

    if args.scenario == "custom":
        if args.requests is None or args.concurrency is None:
            parser.error("--requests and --concurrency are required when using the 'custom' scenario.")

    reqs = args.requests if args.requests is not None else (100 if args.scenario == "flash_sale" else 20)
    conc = args.concurrency if args.concurrency is not None else (15 if args.scenario == "flash_sale" else 2)

    if reqs <= 0 or conc <= 0:
        parser.error("Requests and concurrency must be strictly positive integers (> 0).")

    scenario_names = {"baseline": "BASELINE", "flash_sale": "AUTORECOVER_SURGE", "custom": "CUSTOM"}

    asyncio.run(run_scenario(args.url, reqs, conc, scenario_names[args.scenario], args.fault_type, args.fault_target))

if __name__ == "__main__":
    main()