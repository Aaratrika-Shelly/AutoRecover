# AutoRecover Dependency Graph & Blast-Radius Analysis

Shared Python module (`Aaratrika-Shelly/AutoRecover#12`) modeling the AutoRecover workload dependency topology with NetworkX and computing routing-state-aware blast radius for the Recovery Policy Engine, Recovery Worker, and Incident Management API.

## Architecture & Direction Convention

Edges follow standard request-flow direction (`source` calls/depends on `target`):

```text
order-service --depends_on--> inventory-router --routes_to--> inventory-a / inventory-b
order-service --publishes_to--> payment-queue <--consumes_from-- payment-service
```

- **Reverse Traversal:** Blast radius is calculated on the effective synchronous request graph using `networkx.ancestors(effective_sync_graph, failed_service)` without reversing underlying graph edges.
- **Routing-State Awareness:** `RoutingConfigRepository` reads `autorecover-routing-config` from DynamoDB with `ConsistentRead=True`. Inactive `routes_to` edges are excluded from active-path blast-radius traversal.
- **Active vs. Standby Distinction:** Failures on the active inventory target (`inventory-a` or `inventory-b`) return `impact_scope="ACTIVE_PATH"` with upstream callers (`["inventory-router", "order-service"]`). Failures on the current standby target return `impact_scope="STANDBY_CAPACITY"`, `standby_redundancy_lost=True`, and an empty synchronous `affected_services` list.
- **Async SQS Decoupling:** `publishes_to` / `consumes_from` edges around `payment-queue` are excluded from synchronous blast radius and surfaced separately in `async_decoupled_services`.

## Usage

```python
from app import DependencyGraphService, init_fastapi_dependency_graph

# Standalone / Recovery Worker usage (reads DynamoDB autorecover-routing-config)
service = DependencyGraphService.create()
result = service.analyze_blast_radius("inventory-a")

# FastAPI startup initialization
# init_fastapi_dependency_graph(fastapi_app)
```

## Running Tests

From the repository root (with `.venv` containing `networkx`, `pydantic`, `boto3`, `moto`, `pytest`, `PyYAML`):

```bash
.venv/bin/pytest -v control-plane/dependency_graph/tests
```
