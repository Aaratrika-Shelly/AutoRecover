# AutoRecover — Shared AWS Deployment & Environment Guide

**Issue:** `Aaratrika-Shelly/AutoRecover#22`

This document defines the shared AWS SAM deployment structure, environment parameterization, resource ownership, least-privilege IAM boundaries, AWS Amplify frontend hosting workflow, and stack cleanup procedures for AutoRecover.

---

## 1. Infrastructure Layout

| File | Purpose |
|---|---|
| `infrastructure/template.yaml` | Integrated AWS SAM template defining all shared DynamoDB tables, SQS queues, Workload Lambdas, CloudWatch alarms, EventBridge rules, Control-Plane Lambdas, and API Gateways. |
| `infrastructure/samconfig.toml` | Shared SAM CLI defaults (`dev` / `prod` stack names, `ap-south-1`, cached parallel builds, `CAPABILITY_IAM`). |
| `frontend/amplify.yml` | AWS Amplify build specification for the Next.js App Router dashboard (`frontend/`). |
| `frontend/.env.example` | Server-side environment variable template for local Next.js development and Amplify configuration. |

### Shared Packaging Convention

- **Workload Lambdas:** Each workload service (`inventory_service`, `inventory_router`, `order_service`, `payment_service`) owns its own `CodeUri` (`../workload/<service>/`) and `requirements.txt`.
- **Control-Plane Lambdas:** `RecoveryWorkerFunction` (`recovery_worker_lambda.lambda_handler`) and `IncidentManagementApiFunction` (`api_lambda.lambda_handler`) share `CodeUri: ../control-plane/` and `control-plane/requirements.txt` so SAM bundles `dependency_graph` and `recovery_policy` without duplicating domain logic.

---

## 2. Parameters & Environment Configuration

All cross-resource identifiers are passed via CloudFormation `Ref` / `Fn::GetAtt` / `Fn::Sub` rather than hardcoded AWS ARNs or endpoints.

| Parameter | Default | Description |
|---|---|---|
| `Environment` | `dev` | Deployment stage (`dev` \| `staging` \| `prod`), exported via `DEPLOYMENT_ENV` |
| `LogLevel` | `INFO` | Global Lambda structured log level (`DEBUG` \| `INFO` \| `WARNING` \| `ERROR`) |
| `VerificationSku` | `SKU-123` | SKU probed by `RecoveryWorkerFunction` during post-recovery checkout verification |
| `RecoveryCooldownSeconds` | `60` | Default cooldown duration between recovery actions on a target |
| `RecoveryMaxRetries` | `2` | Maximum automated recovery attempts permitted per incident |
| `DashboardApiKey` | `""` (`NoEcho: true`) | Secret key for dashboard read routes (`X-Dashboard-API-Key`) |
| `OperatorApiKey` | `""` (`NoEcho: true`) | Secret key for operator routes (`X-Operator-API-Key`) |
| `PaymentSimulatedOutcome` | `auto` | Payment simulation mode (`auto` \| `success` \| `failure`) |
| `PaymentSimulatedFailureRatePercent` | `0` | Deterministic failure percentage in `auto` mode (`0`–`100`) |

> **Secret Hygiene:** Never commit real `DashboardApiKey` or `OperatorApiKey` values, `.env.local`, or AWS credentials to source control. Pass secrets at deploy time via `--parameter-overrides` or AWS Amplify environment configuration.

---

## 3. Resource Ownership & Least-Privilege IAM Boundaries

Every Lambda execution role is scoped strictly to the specific tables, GSIs, queues, and downstream Lambdas required by its component (no wildcard `*` resources):

| Component (Lambda) | Plane | Owned / Permitted Resources & Actions |
|---|---|---|
| `InventoryServiceAFunction` | Workload | `InventoryTable` & `ReservationsTable` (`DynamoDBCrudPolicy`); `ReservedConcurrentExecutions: 5` |
| `InventoryServiceBFunction` | Workload | `InventoryTable` & `ReservationsTable` (`DynamoDBCrudPolicy`); no reserved cap (warm standby) |
| `InventoryRouterFunction` | Workload | `RoutingConfigTable` (`DynamoDBReadPolicy` only); `lambda:InvokeFunction` on `InventoryServiceAFunction` & `InventoryServiceBFunction` |
| `OrderServiceFunction` | Workload | `OrdersTable` & `IdempotencyTable` (`DynamoDBCrudPolicy`); `lambda:InvokeFunction` on `InventoryRouterFunction`; exposed on Workload `ServerlessRestApi` |
| `PaymentServiceFunction` | Workload | `OrdersTable` (`GetItem`, `UpdateItem`), `PaymentIdempotencyTable` (`GetItem`, `PutItem`, `UpdateItem`, `DeleteItem`), `lambda:InvokeFunction` on `InventoryRouterFunction`, SQS source `PaymentQueue` (`ReportBatchItemFailures`) |
| `RecoveryWorkerFunction` | Control | `EventDeduplicationTable` (`GetItem`, `PutItem`, `UpdateItem`), `RoutingConfigTable` (`GetItem`, `PutItem`, `UpdateItem`), `IncidentsTable` + `gsi-status-updated` (`GetItem`, `PutItem`, `UpdateItem`, `Query`), `AuditLogsTable` (append-only `PutItem` only), `RecoveryActionsTable` + `gsi-incident-id` (`GetItem`, `PutItem`, `UpdateItem`, `Query`), `PoliciesTable` (`GetItem`, `Query`, `Scan`), `PolicyGuardrailsTable` (`GetItem`, `PutItem`, `UpdateItem`), `lambda:InvokeFunction` on `InventoryServiceAFunction` & `InventoryServiceBFunction` |
| `IncidentManagementApiFunction` | Control | `IncidentsTable` + `gsi-status-updated` (`GetItem`, `Query`), `AuditLogsTable` (`Query`, `PutItem`), `RecoveryActionsTable` + `gsi-incident-id` (`GetItem`, `Query`, `PutItem`, `UpdateItem`), `RoutingConfigTable` (`GetItem`), `PoliciesTable` (`GetItem`, `Query`, `Scan`), `PolicyGuardrailsTable` (`GetItem`, `PutItem`, `UpdateItem`), `EvaluationRunsTable` + `gsi-mode-started` (`GetItem`, `PutItem`, `UpdateItem`, `Query`), `lambda:InvokeFunction` on `RecoveryWorkerFunction`, `InventoryServiceAFunction`, `InventoryServiceBFunction`; exposed on `ControlPlaneApi` |

---

## 4. Backend Deployment Sequence (AWS SAM)

### Prerequisites
- AWS CLI configured with deployment permissions (`aws sts get-caller-identity`)
- AWS SAM CLI (`sam --version`)
- Python 3.12

### Step 1 — Validate & Lint Template
```bash
cd infrastructure
sam validate --lint
```

### Step 2 — Build & Deploy
Generate strong API keys locally (do not commit them):
```bash
export DASHBOARD_KEY=$(openssl rand -hex 24)
export OPERATOR_KEY=$(openssl rand -hex 24)

cd infrastructure
sam build
sam deploy --config-env default \
  --parameter-overrides \
    "Environment=dev LogLevel=INFO VerificationSku=SKU-123 RecoveryCooldownSeconds=60 RecoveryMaxRetries=2 DashboardApiKey=${DASHBOARD_KEY} OperatorApiKey=${OPERATOR_KEY}"
```
For production, use `--config-env prod` (`stack_name = "autorecover-prod"`).

### Step 3 — Inspect Stack Outputs
Retrieve the generated endpoints and resource names:
```bash
aws cloudformation describe-stacks \
  --stack-name autorecover-dev \
  --query "Stacks[0].Outputs" \
  --output table
```
Key outputs used by dependent components:
- `ControlPlaneApiUrl` — Base URL for the frontend Next.js proxy (`CONTROL_PLANE_API_URL`)
- `OrderServiceApiUrl` / `WorkloadCheckoutUrl` — Workload API URL for `workload/simulator/flash_sale_simulator.py` and `RecoveryWorkerFunction` verification
- `RoutingConfigTableName` & `InventoryTableName` — Tables to seed before running the demo

### Step 4 — Seed Initial Routing & Inventory Data
1. Seed `autorecover-routing-config` so `InventoryRouterFunction` and `RecoveryWorkerFunction` start with `inventory-a` active:
   ```bash
   aws dynamodb put-item \
     --table-name autorecover-routing-config \
     --item file://workload/inventory_router/initial_routing_config.json
   ```
2. Seed `autorecover-inventory` with `SKU-123` (used by `RecoveryWorkerFunction` verification and the flash-sale simulator) and `SKU-456`:
   ```bash
   aws dynamodb put-item \
     --table-name autorecover-inventory \
     --item '{"sku":{"S":"SKU-123"},"available_qty":{"N":"15000"},"reserved_qty":{"N":"0"},"updated_at":{"S":"2026-12-20T00:00:00Z"}}'
   aws dynamodb put-item \
     --table-name autorecover-inventory \
     --item '{"sku":{"S":"SKU-456"},"available_qty":{"N":"15000"},"reserved_qty":{"N":"0"},"updated_at":{"S":"2026-12-20T00:00:00Z"}}'
   ```

### Updating Individual Components
SAM computes per-function code hashes; changing code inside a single service directory (for example `workload/payment_service/` or `control-plane/api/`) and re-running `sam build && sam deploy` updates only the affected Lambda function without replacing stateful DynamoDB tables or queues.

---

## 5. Frontend Deployment (AWS Amplify)

The Next.js dashboard (`frontend/`) uses server-side Route Handlers (`/api/control-plane/[...path]`) so API credentials remain strictly on the server.

1. Connect the repository in **AWS Amplify Hosting** and select **Next.js (SSR)** using `frontend/amplify.yml` (monorepo `appRoot: frontend`).
2. Configure the following **Amplify Environment Variables** (never prefix with `NEXT_PUBLIC_`):
   - `CONTROL_PLANE_API_URL` = `<ControlPlaneApiUrl output without trailing slash>` (e.g., `https://xxxxxxxxxx.execute-api.ap-south-1.amazonaws.com/Prod`)
   - `DASHBOARD_API_KEY` = `<same DashboardApiKey deployed to SAM>`
   - `OPERATOR_API_KEY` = `<same OperatorApiKey deployed to SAM>`
   - `AUTORECOVER_USE_MOCK` = `false`
3. Trigger a build; Amplify runs `npm ci`, `npm run typecheck`, `npm run lint`, and `npm run build`.

For local development against a deployed backend, copy `frontend/.env.example` to `frontend/.env.local`, populate the three values above, and run `npm run dev`.

---

## 6. Troubleshooting & Cleanup

### Common Issues
- **`503 SERVICE_UNAVAILABLE` on `/api/control-plane/*`:** Verify `CONTROL_PLANE_API_URL`, `DASHBOARD_API_KEY`, and `OPERATOR_API_KEY` are set in `.env.local` or Amplify environment variables.
- **Checkout verification fails after failover:** Ensure `SKU-123` (or `VerificationSku`) exists in `autorecover-inventory` with `available_qty >= 1`.
- **Inventory Router returns `missing_routing_config`:** Ensure `workload/inventory_router/initial_routing_config.json` was seeded into `autorecover-routing-config`.

### Cleanup After Demo
Delete the SAM stack and Amplify app to avoid ongoing AWS charges:
```bash
aws cloudformation delete-stack --stack-name autorecover-dev
# Or with SAM CLI:
cd infrastructure && sam delete --stack-name autorecover-dev
```
Delete the Amplify application from the AWS Amplify Console or via:
```bash
aws amplify delete-app --app-id <AMPLIFY_APP_ID>
```
