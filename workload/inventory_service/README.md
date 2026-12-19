# AutoRecover Inventory Services (A & B)

Shared AWS Lambda implementation for **Inventory Service A** (primary) and **Inventory Service B** (warm standby), operating on the shared authoritative DynamoDB tables defined in `docs/schemas.md`.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `SERVICE_ID` | `inventory-a` | Instance identity (`inventory-a` or `inventory-b`) |
| `SERVICE_ROLE` | `primary` | Instance role (`primary` or `standby`) |
| `INVENTORY_TABLE` | `autorecover-inventory` | DynamoDB stock table (`PK: sku`) |
| `RESERVATIONS_TABLE` | `autorecover-reservations` | DynamoDB reservations table (`PK: reservation_id`) |
| `LOG_LEVEL` | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

## Supported Lambda Operations

Invoked via AWS Lambda (`boto3` `lambda:InvokeFunction`):

- `operation: "reserve"` — Atomically deducts `available_qty`, increments `reserved_qty`, and writes a `RESERVED` record (`res-{order_id}`) via DynamoDB `TransactWriteItems`. Idempotent on identical retries; returns `409 INSUFFICIENT_INVENTORY` or `409 IDEMPOTENCY_CONFLICT` on conflicts.
- `operation: "release"` — Atomically transitions `RESERVED → RELEASED` and restores `available_qty` (idempotent if already `RELEASED`).
- `operation: "confirm"` — Atomically transitions `RESERVED → CONFIRMED` and clears `reserved_qty` after payment completes (idempotent if already `CONFIRMED`).
- `operation: "health_check"` — Returns `{"status": "healthy", "service": SERVICE_ID, "timestamp": "..."}`.

## Running Tests Locally

```bash
cd workload/inventory_service
pytest
```
