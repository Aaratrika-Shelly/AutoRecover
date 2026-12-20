# AutoRecover Payment Service

Workload-plane AWS Lambda function that consumes queued payment jobs from Amazon SQS, runs deterministic payment simulation, conditionally updates `autorecover-orders`, and confirms or releases inventory reservations through the Inventory Service Lambda.

## Architectural Position

```text
Order Service ──► Amazon SQS (autorecover-payment-queue) ──► Payment Service (Lambda)
                         │                                      │            │
                         └──► DLQ (autorecover-payment-dlq)     │            ▼
                                                                │    Inventory Service Lambda
                                                                │     (confirm / release)
                                                                ▼
                                                 DynamoDB: autorecover-orders
                                                           autorecover-payment-idempotency
```

- **No public HTTP endpoint** (invoked strictly by the SQS event source mapping).
- **No synchronous callback to Order Service** (Order Service exposes outcomes via `GET /api/v1/orders/{order_id}`).
- **Independent of Recovery Worker** and control-plane recovery policies.

## SQS Message Contract (`docs/schemas.md` Section 9.4)

```json
{
  "job_id": "payjob-001",
  "order_id": "order-a1b2c3d4",
  "customer_id": "customer-001",
  "reservation_id": "res-order-a1b2c3d4",
  "items": [
    { "sku": "SKU-123", "quantity": 2 }
  ],
  "idempotency_key": "order-a1b2c3d4-payment",
  "enqueued_at": "2026-12-18T09:01:05Z"
}
```

Messages are validated strictly with Pydantic 2 (`PaymentJobMessage`): required identifiers must be non-empty strings, `items` must contain at least one SKU with a strict positive integer `quantity`, and `enqueued_at` must be a valid UTC ISO 8601 / RFC 3339 timestamp (`Z` or `+00:00`).

### Batch Failure & DLQ Policy

The handler uses AWS Lambda Powertools Batch Processing (`BatchProcessor` with `EventType.SQS` and `ReportBatchItemFailures`, `raise_on_entire_batch_failure=False`):

- Valid records succeed independently even when another record in the same batch fails.
- Failed record IDs are returned in `batchItemFailures`.
- Malformed messages fail validation and are returned in `batchItemFailures`, allowing bounded retries (`maxReceiveCount: 3`) before landing in `autorecover-payment-dlq` for inspection without corrupting order state.
- Duplicate messages for already-finalized (`PAID` / `PAYMENT_FAILED`) or `CANCELLED` orders are acknowledged safely without repeating side effects.
- Transient AWS errors (`ClientError`, `BotoCoreError`, `IdempotencyPersistenceLayerError`, `IdempotencyAlreadyInProgressError`, reservation `5xx`/throttle/timeout errors) are retried through `batchItemFailures`.

## Payment Simulation

`app/simulator.py` provides `DeterministicPaymentSimulator` with no external payment gateway, no card data, no randomness, and no timing dependency:

- `SIMULATED_OUTCOME=auto` (default): hashes `order_id` with SHA-256 and compares against `SIMULATED_FAILURE_RATE_PERCENT` (`0`–`100`). With `0` (default), all orders deterministically succeed; with `100`, all fail.
- `SIMULATED_OUTCOME=success`: always returns `PAID`.
- `SIMULATED_OUTCOME=failure`: always returns `PAYMENT_FAILED`.
- Tests can also inject explicit `failure_order_ids` or a custom `PaymentSimulator`.

## Order State Transitions & Cross-Service Consistency

Authoritative order states follow `docs/schemas.md` Section 9.3:

- `PENDING_PAYMENT` → `PAID` (conditional update), then invokes Inventory Service `operation: "confirm"`.
- `PENDING_PAYMENT` → `PAYMENT_FAILED` (conditional update), then invokes Inventory Service `operation: "release"`.
- Already `PAID` or `PAYMENT_FAILED`: safely treated as `ALREADY_PROCESSED`; never overwritten.
- `CANCELLED`: safely treated as `IGNORED_CANCELLED`; never overwritten and no inventory call is made.
- Payment and reservation updates span separate DynamoDB/Lambda operations and are **not** jointly atomic:
  - If `confirm` or `release` fails after the order status transitioned, the service records `status: "COMPENSATION_PENDING"`, preserves the additive `payment_outcome` field (`PAID` or `PAYMENT_FAILED`), stores a sanitized `compensation_error`, and re-raises so SQS retries without caching a false success in Powertools Idempotency.
  - On retry, the service reads the preserved `payment_outcome` and only retries the matching `confirm` or `release` call. Once it succeeds, the order transitions back from `COMPENSATION_PENDING` to `PAID` or `PAYMENT_FAILED` and clears `compensation_error`.
  - If an order is in `COMPENSATION_PENDING` **without** `payment_outcome` (e.g., set by Order Service before payment ran), Payment Service refuses to guess an outcome and raises `OrderStateConflictError`.

> **Contract Notes:**
> - `docs/api-contracts.md` Section 6 omits `operation: "confirm"`, although `docs/architecture.md`, `docs/schemas.md`, and `workload/inventory_service` implement it. Payment Service uses the existing `ConfirmReservationRequest` / `ReleaseReservationRequest` contract.
> - `payment_outcome` is an optional additive attribute on `autorecover-orders` (allowed by `docs/schemas.md` Section 1) used solely to preserve the payment result across `COMPENSATION_PENDING` retries.
> - In `infrastructure/template.yaml`, `INVENTORY_FUNCTION_ARN` currently references `InventoryServiceAFunction` because `InventoryRouter` is not yet merged on `main`. Once `InventoryRouter` is deployed, point `INVENTORY_FUNCTION_ARN` (and the corresponding `lambda:InvokeFunction` IAM statement) to the router ARN so confirms and releases benefit from active failover.

## Idempotency

Uses **AWS Lambda Powertools for Python Idempotency** (`@idempotent_function`) backed by the dedicated `autorecover-payment-idempotency` DynamoDB table (`PK: id`, TTL attribute: `expiration`):

- Business-level key: `order_id` (`event_key_jmespath="order_id"`).
- Payload validation: `[order_id, customer_id, reservation_id, items]` with SHA-256 hashing so conflicting requests reusing the same `order_id` raise `IdempotencyValidationError`.
- In-progress expiry is derived automatically by Powertools v3 from `lambda_context.get_remaining_time_in_millis()` via `register_lambda_context(context)`.
- Conditional DynamoDB updates on `autorecover-orders` remain mandatory defense-in-depth against expired records, concurrent workers, or out-of-order deliveries.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `SERVICE_ID` | `payment-service` | Structured log service identifier |
| `ORDERS_TABLE` | `autorecover-orders` | DynamoDB orders table (`PK: order_id`) |
| `IDEMPOTENCY_TABLE` | `autorecover-payment-idempotency` | Powertools idempotency table (`PK: id`, TTL: `expiration`) |
| `INVENTORY_FUNCTION_ARN` | `autorecover-inventory-a` | Target Inventory Service Lambda ARN (or Router ARN) |
| `IDEMPOTENCY_EXPIRES_AFTER_SECONDS` | `86400` | Completed idempotency record TTL in seconds |
| `SIMULATED_OUTCOME` | `auto` | `auto`, `success`, or `failure` |
| `SIMULATED_FAILURE_RATE_PERCENT` | `0` | Deterministic failure rate (`0`–`100`) in `auto` mode |
| `LOG_LEVEL` | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

## Required IAM Permissions (Least Privilege)

- `autorecover-orders`: `dynamodb:GetItem`, `dynamodb:UpdateItem`
- `autorecover-payment-idempotency`: `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem`, `dynamodb:DeleteItem`
- Inventory Service Lambda ARN: `lambda:InvokeFunction`
- SQS event source mapping (generated by SAM): `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:GetQueueAttributes`, `sqs:ChangeMessageVisibility`

## Deployment (AWS SAM)

```bash
sam build --template-file infrastructure/template.yaml
sam deploy --guided
```

`PaymentQueue` is configured with `VisibilityTimeout: 180` (6× the 30s Lambda timeout) and `maxReceiveCount: 3` pointing to `PaymentDeadLetterQueue`.

## Running Tests Locally

```bash
cd workload/payment_service
python3 -m pip install -r requirements-dev.txt
pytest
```
