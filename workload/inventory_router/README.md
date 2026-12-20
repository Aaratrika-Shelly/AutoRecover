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

The authoritative schema is defined in `docs/schemas.md`, Section 3 (v1.1). Supported active values are `inventory-a` and `inventory-b`. Circuit-breaker states are `CLOSED`, `OPEN`, and `HALF_OPEN`.

### `HALF_OPEN` routing behaviour

Because `docs/schemas.md` v1.1 and `docs/api-contracts.md` list `HALF_OPEN` as a valid circuit-breaker state without specifying router forwarding or probe-only semantics, the router currently handles states as follows:

- `CLOSED` → forwards request to the configured `active_inventory`.
- `OPEN` → fails fast with `503 SERVICE_UNAVAILABLE` without invoking any target.
- `HALF_OPEN` → **currently permits requests** to the configured `active_inventory` (treated as non-`OPEN`).

> **Pending team confirmation:** Confirm whether `HALF_OPEN` should continue permitting normal checkout traffic or fail fast (`503 SERVICE_UNAVAILABLE`) until the Recovery Worker finishes verification and transitions the target back to `CLOSED`. Do not change this behaviour without updating the shared contract.

### Initial routing configuration bootstrap

`RoutingConfigTable` (`autorecover-routing-config`) starts empty after SAM deployment. Until the `inventory-routing` record exists, requests fail with `503 SERVICE_UNAVAILABLE` (`missing_routing_config`).

Seed the initial v1.1 record using the checked-in DynamoDB JSON item (`workload/inventory_router/initial_routing_config.json`):

```bash
aws dynamodb put-item \
  --table-name autorecover-routing-config \
  --item file://workload/inventory_router/initial_routing_config.json \
  --condition-expression "attribute_not_exists(config_id)"
```

The `--condition-expression` makes bootstrapping safe to re-run without overwriting an active failover configuration. Both targets (`inventory-a` and `inventory-b`) start `CLOSED` with `failure_count: 0` and `version: 1`, with `active_inventory: "inventory-a"` and `standby_inventory: "inventory-b"`.

To verify the record exists:

```bash
aws dynamodb get-item \
  --table-name autorecover-routing-config \
  --key '{"config_id": {"S": "inventory-routing"}}' \
  --consistent-read
```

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
sam validate --template-file infrastructure/template.yaml
sam build --template-file infrastructure/template.yaml
sam deploy --guided --template-file infrastructure/template.yaml
```

After deploying the stack, run the initial routing configuration bootstrap command above before sending checkout requests through `InventoryRouterFunction`.

The template deploys the router independently as `InventoryRouterFunction` and does not add an API Gateway event for it. Environment variables and the read IAM policy reference `RoutingConfigTable`, `InventoryServiceAFunction`, and `InventoryServiceBFunction` via CloudFormation `Ref` intrinsics rather than hardcoded physical names.
