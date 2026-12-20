# Dynamic Inventory Router

The Inventory Router is an internal Lambda between the Order Service and Inventory A/B. It is not exposed by API Gateway.

## Responsibility

For each request, the router:

1. Reads `autorecover-routing-config` for `config_id = "inventory-routing"` with `ConsistentRead=True`.
2. Reads `active_inventory` and resolves `targets[active_inventory]`.
3. Rejects the request if the active target breaker is `OPEN`.
4. Invokes the configured active Inventory Lambda synchronously with `InvocationType=RequestResponse`.
5. Returns the downstream `{status_code, body}` response unchanged.

The router does not choose a standby, perform health checks, or update routing or circuit-breaker state. Recovery and failover decisions belong exclusively to the Recovery Worker.

## Routing configuration

The authoritative schema is defined in `docs/schemas.md`, Section 3. Supported active values are `inventory-a` and `inventory-b`. Circuit-breaker states are `CLOSED`, `OPEN`, and `HALF_OPEN`. `HALF_OPEN` has no separate router semantics because the contracts define no forwarding behavior for that state; it is therefore treated as non-OPEN and routed to the configured active target. Maintainers should clarify whether `HALF_OPEN` should fail fast or receive probes before changing this behavior.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `ROUTING_CONFIG_TABLE` | `autorecover-routing-config` | Routing configuration DynamoDB table |
| `INVENTORY_A_FUNCTION` | `autorecover-inventory-a` | Inventory A Lambda identifier |
| `INVENTORY_B_FUNCTION` | `autorecover-inventory-b` | Inventory B Lambda identifier |
| `LOG_LEVEL` | `INFO` | Structured log level |

## IAM permissions

The router execution role is granted read access to `autorecover-routing-config` and `lambda:InvokeFunction` only for Inventory A and Inventory B. It has no public API route and no routing-table write permission.

## Request and response flow

The original request object is JSON-serialized and passed to the selected Lambda without field changes. A successful downstream response must contain an integer `status_code` and object `body`. Lambda `FunctionError`, missing/malformed payloads, and invalid response structures return a safe router error envelope instead of internal exception details.

## Local setup and tests

```bash
cd workload/inventory_router
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
```

## SAM deployment

From the repository root:

```bash
sam build --template-file infrastructure/template.yaml
sam deploy --guided --template-file infrastructure/template.yaml
```

The template deploys the router independently as `InventoryRouterFunction` and does not add an API Gateway event for it.
