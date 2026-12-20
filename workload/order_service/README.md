# AutoRecover — Order Service

## 1. Overview

The Order Service handles customer checkout requests for AutoRecover.

Its responsibilities include:

- Validating checkout requests.
- Preventing duplicate requests using idempotency keys.
- Reserving inventory through the Dynamic Inventory Router.
- Persisting orders and idempotency records in DynamoDB.
- Releasing inventory when order persistence fails.
- Returning consistent API responses and errors.

**Technology:** Python, FastAPI, Pydantic, boto3, DynamoDB and AWS Lambda (Mangum).

## 2. Checkout API

**Endpoint:** `POST /api/v1/checkout`

Example request:

```json
{
  "customer_id": "customer-001",
  "items": [
    {
      "sku": "SKU-123",
      "quantity": 2
    }
  ],
  "idempotency_key": "checkout-req-001"
}
```

Example successful response:

```json
{
  "order_id": "order-a1b2c3d4",
  "status": "PENDING_PAYMENT",
  "reservation_id": "res-order-a1b2c3d4",
  "message": "Order accepted for asynchronous payment processing"
}
```

The endpoint returns HTTP `202 Accepted`.

## 3. Checkout Workflow

1. Validate the incoming checkout request.
2. Calculate a SHA-256 request hash.
3. Check whether the idempotency key has already been used.
4. Claim the idempotency key in the repository.
5. Invoke the Inventory Router Lambda to reserve inventory.
6. Construct the order with `PENDING_PAYMENT` status.
7. Atomically persist the order and complete the idempotency record.
8. If persistence fails, release the inventory reservation.
9. If compensation also fails, raise a `CompensationError` for recovery.

Reusing an idempotency key with a different request payload results in an idempotency conflict.

**Implementation note:** The current Order Service persists the order and reserves inventory. Publishing an SQS payment job and processing payment are not yet implemented in this service. `PENDING_PAYMENT` does not indicate successful payment.

## 4. Architecture and Integrations

### Inventory Router

Implementation: `app/adapters/inventory_lambda.py`

The production `InventoryLambdaRouter` invokes the deployed Inventory Router Lambda using boto3.

Supported operations:

- Reserve inventory.
- Release a reservation during compensation.
- Use deterministic reservation and release idempotency keys.
- Map downstream errors to service-level exceptions.

### DynamoDB Repository

Implementation: `app/repositories/dynamodb.py`

The production repository uses:

| Table | Partition key | Purpose |
|---|---|---|
| `autorecover-orders` | `order_id` | Stores order records |
| `autorecover-idempotency` | `idempotency_lookup` | Stores checkout idempotency records |

The idempotency lookup key is:

`customer_id#idempotency_key`

The repository uses conditional writes to claim idempotency keys and `TransactWriteItems` to atomically save an order and complete its idempotency record.

### Dependency injection

Local execution uses:

- `InMemoryOrderRepository`
- `MockInventoryRouter`

Production execution uses:

- `DynamoDBOrderRepository`
- `InventoryLambdaRouter`

Production dependencies are selected through the application initialization logic in `app/main.py`.

## 5. Environment Variables

| Variable | Default / Example | Description |
|---|---|---|
| `AWS_REGION` | `ap-south-1` | AWS region |
| `APP_ENV` | `production` | Enables production dependency injection |
| `ORDERS_TABLE` | `autorecover-orders` | Orders DynamoDB table |
| `IDEMPOTENCY_TABLE` | `autorecover-idempotency` | Idempotency DynamoDB table |
| `INVENTORY_ROUTER_FUNCTION` | `autorecover-inventory-router` | Inventory Router Lambda name |

AWS credentials should be provided through the standard AWS credential chain or Lambda execution role. Never hardcode credentials.

## 6. Local Setup

Requirements:

- Python 3.10 or newer
- pip

From the repository root:

```bash
cd workload/order_service
pip install -r requirements.txt
pip install uvicorn
uvicorn app.main:app --reload
```

The API runs locally at:

`http://127.0.0.1:8000`

Useful endpoints:

- Health: `GET /health`
- Checkout: `POST /api/v1/checkout`
- Interactive API documentation: `/docs`

Local execution uses mock dependencies unless production mode is enabled.

## 7. Running Tests

From the repository root:

```bash
python -m pytest workload/order_service/tests -v
```

The tests cover:

- Successful checkout and inventory reservation.
- Insufficient inventory.
- Duplicate checkout requests.
- Idempotency conflicts.
- Persistence failures and compensation.
- Inventory service unavailability.
- API error mappings.
- DynamoDB transaction behavior.
- Inventory Router Lambda adapter payloads and errors.

Tests use mocked dependencies and do not require a live AWS deployment.

## 8. AWS SAM Deployment

The shared SAM template is located at:

`infrastructure/template.yaml`

The current template defines inventory services, the Inventory Router and shared inventory/routing DynamoDB resources.

**Remaining deployment work:** The current template does not yet define the Order Service Lambda resource.

To deploy the Order Service through SAM, add:

- An `AWS::Serverless::Function` resource.
- `CodeUri: ../workload/order_service/`.
- `Handler: app.main.lambda_handler`.
- Environment variables for both DynamoDB tables and the Inventory Router Lambda.
- DynamoDB permissions for orders and idempotency tables.
- `lambda:InvokeFunction` permission for the Inventory Router.
- An appropriate checkout API entry point.

After configuring the deployment resources:

```bash
sam validate --template-file infrastructure/template.yaml
sam build --template-file infrastructure/template.yaml
sam deploy --guided --template-file infrastructure/template.yaml
```

Deployment requires a configured AWS account and appropriate permissions.

## 9. Inventory Routing Bootstrap

The Inventory Router requires an initial record in:

`autorecover-routing-config`

The partition key must be:

`config_id = inventory-routing`

An initial configuration should contain:

- `active_inventory`
- `standby_inventory`
- `targets` with circuit-breaker states and failure counts
- `version`
- `updated_at`
- `updated_by`

Example initial configuration (plain JSON):

```json
{
  "config_id": "inventory-routing",
  "active_inventory": "inventory-a",
  "standby_inventory": "inventory-b",
  "targets": {
    "inventory-a": {
      "circuit_breaker_state": "CLOSED",
      "failure_count": 0,
      "opened_at": null,
      "cooldown_until": null
    },
    "inventory-b": {
      "circuit_breaker_state": "CLOSED",
      "failure_count": 0,
      "opened_at": null,
      "cooldown_until": null
    }
  },
  "active_incident_id": null,
  "lock_expires_at": null,
  "cooldown_until": null,
  "version": 1,
  "updated_at": "2026-12-20T00:00:00Z",
  "updated_by": "initial-bootstrap",
  "reason": "Initial inventory routing configuration"
}
```

The record must be inserted into DynamoDB using the attribute types required by the AWS CLI or SDK. Do not overwrite an existing routing configuration during bootstrap.

The shared schema is documented in `docs/schemas.md`.

## 10. Project Structure

```text
workload/order_service/
├── app/
│   ├── adapters/
│   │   └── inventory_lambda.py
│   ├── repositories/
│   │   ├── base.py
│   │   ├── memory.py
│   │   └── dynamodb.py
│   ├── main.py
│   ├── models.py
│   └── services.py
├── tests/
│   ├── test_api.py
│   ├── test_checkout.py
│   ├── test_dynamodb.py
│   └── test_inventory_lambda.py
├── requirements.txt
└── README.md

## 11. Shared Contracts

The Order Service follows the shared architecture contracts:

- `docs/schemas.md`
- `docs/api-contracts.md`

These documents define the shared DynamoDB schemas, idempotency behavior, order lifecycle and API response conventions.
