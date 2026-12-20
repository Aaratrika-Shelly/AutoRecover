# AutoRecover — API, Lambda & Event Integration Contracts

**Issue:** `Aaratrika-Shelly/AutoRecover#2` — Define shared architecture contracts  
**Status:** Updated MVP Contract (v1.1 — Addressing PR #7 Review Feedback)  
**Authoritative Baseline:** `Aaratrika-Shelly/AutoRecover` `main` (`README.md`)

---

## 1. General Conventions & Route Ownership

- **Content-Type:** `application/json`, `snake_case` properties, UTC ISO 8601 / RFC 3339 timestamps (`Z`).
- **No Sensitive Data:** Never return internal stack traces, secrets, API keys, or payment-card details.

### API Gateway Route Mapping (Workload vs. Control Plane)

Even where both planes share `/api/v1` path conventions, public HTTP routes are cleanly partitioned by plane and target service:

| Route | Plane / Gateway | Target Service | Purpose |
|---|---|---|---|
| `GET /health` | Workload | `Order Service` | Public workload ingress health probe |
| `POST /api/v1/checkout` | Workload | `Order Service` | Submit checkout request (`202 Accepted`) |
| `GET /api/v1/orders/{order_id}` | Workload | `Order Service` | Poll eventual order/payment status |
| `GET /api/v1/health` | Control Plane | `FastAPI Recovery API` | Control-plane API process health |
| `GET /api/v1/services` | Control Plane | `FastAPI Recovery API` | List services and observed health |
| `GET /api/v1/dependency-graph` | Control Plane | `FastAPI Recovery API` | Retrieve nodes and directed edges |
| `GET /api/v1/incidents` | Control Plane | `FastAPI Recovery API` | Paginated incident list |
| `GET /api/v1/incidents/{incident_id}` | Control Plane | `FastAPI Recovery API` | Incident detail + audit timeline |
| `GET /api/v1/incidents/{incident_id}/actions` | Control Plane | `FastAPI Recovery API` | Paginated recovery action history for an incident |
| `GET /api/v1/routing/inventory` | Control Plane | `FastAPI Recovery API` | Read-only current routing configuration |
| `POST /api/v1/recovery/actions` | Control Plane | `FastAPI Recovery API` | Operator-triggered recovery action (`202`) |
| `GET /api/v1/recovery/actions/{action_id}` | Control Plane | `FastAPI Recovery API` | Retrieve recovery action execution status |
| `GET /api/v1/metrics` | Control Plane | `FastAPI Recovery API` | Baseline vs. AutoRecover evaluation runs |
| `POST /api/v1/simulations/flash-sale` *(Optional)* | Control Plane | `FastAPI Recovery API` | Optional dashboard trigger/status hook |
| `POST /api/v1/simulation/faults` *(Proposed)* | Control Plane | `FastAPI Recovery API` | Simulator-admin fault activation and cleanup; pending implementation |
---

## 2. Endpoint Access & Authentication Matrix

| Tier | Endpoints / Operations | Auth Mechanism (MVP) |
|---|---|---|
| **Public Workload API** | `GET /health`, `POST /api/v1/checkout`, `GET /api/v1/orders/{order_id}` | Unauthenticated for demo checkout and local `asyncio` + `httpx` load generator |
| **Dashboard Read APIs** | `GET /api/v1/health`, `/services`, `/dependency-graph`, `/incidents*`, `/routing/inventory`, `/recovery/actions/{action_id}`, `/metrics` | Fail-closed API key (`X-Dashboard-API-Key` or `X-Operator-API-Key`) checked with constant-time comparison by FastAPI; Next.js proxies requests server-side so secrets are **never** embedded in browser code |
| **Operator Control APIs** | `POST /api/v1/recovery/actions`, `POST /api/v1/simulations/flash-sale` *(optional)* | Authenticated operator API key (`X-Operator-API-Key`) required; dashboard-only keys receive `403 FORBIDDEN` |
| **Internal Workload Lambdas** | `Inventory Router`, `Inventory A`, `Inventory B`, `Payment Service` | **Not exposed on public API Gateway.** Invoked service-to-service via AWS IAM (`lambda:InvokeFunction` or SQS event source mapping) |
| **Control-Plane Worker** | `Recovery Worker` | AWS IAM execution role for CloudWatch, EventBridge, DynamoDB, and `lambda:InvokeFunction` |
| **Simulator Admin API (Proposed)** | `POST /api/v1/simulation/faults` | `X-Admin-Api-Key`; protected administrative endpoint, pending implementation |
---

## 3. Unified HTTP Error Envelope (All HTTP Endpoints)

Both Control-Plane (`FastAPI Recovery API`) and Workload (`Order Service`) HTTP APIs must serialize errors with this exact envelope (never FastAPI's default `{"detail": ...}`):

```json
{
  "error": {
    "code": "SERVICE_UNAVAILABLE",
    "message": "The requested downstream service is currently unavailable",
    "request_id": "req-001",
    "details": {
      "service": "inventory-a"
    }
  }
}
```

| HTTP Status | Standard Error Code(s) | Meaning |
|---|---|---|
| `400` | `BAD_REQUEST` | Malformed JSON or invalid parameter |
| `401` | `UNAUTHORIZED` | Missing or invalid authentication credentials |
| `403` | `FORBIDDEN` | Caller lacks operator/dashboard permissions |
| `404` | `NOT_FOUND` | Order, incident, action, or service ID does not exist |
| `409` | `INSUFFICIENT_INVENTORY`, `IDEMPOTENCY_CONFLICT`, `STATE_CONFLICT` | Stock shortage, idempotency hash mismatch, in-flight duplicate, or stale version |
| `422` | `VALIDATION_ERROR` | Valid JSON failing schema validation |
| `429` | `RATE_LIMITED` | Rate limit or throttle exceeded |
| `500` | `INTERNAL_SERVER_ERROR` | Unexpected failure (including unrecoverable compensation failure) |
| `503` | `SERVICE_UNAVAILABLE` | Dependency unavailable or circuit breaker `OPEN` |

---

## 4. Control-Plane HTTP Endpoints (`FastAPI Recovery API`)

### 4.1 Control-Plane Health Check
`GET /api/v1/health`

Response (`200 OK`):
```json
{
  "status": "healthy",
  "service": "autorecover-api",
  "timestamp": "2026-12-18T09:00:00Z"
}
```

### 4.2 List Services & Health
`GET /api/v1/services`

Response (`200 OK`):
```json
{
  "services": [
    {
      "id": "order-service",
      "name": "Order Service",
      "type": "workload",
      "health": "degraded",
      "observed_at": "2026-12-18T09:00:05Z"
    },
    {
      "id": "inventory-a",
      "name": "Inventory A",
      "type": "workload",
      "health": "unhealthy",
      "observed_at": "2026-12-18T09:00:05Z"
    },
    {
      "id": "inventory-b",
      "name": "Inventory B",
      "type": "workload",
      "health": "healthy",
      "observed_at": "2026-12-18T09:00:05Z"
    }
  ]
}
```

### 4.3 Retrieve Dependency Graph
`GET /api/v1/dependency-graph`

Response (`200 OK`):
```json
{
  "nodes": [
    {
      "id": "order-service",
      "name": "Order Service",
      "type": "workload",
      "health": "degraded",
      "observed_at": "2026-12-18T09:00:05Z"
    },
    {
      "id": "inventory-router",
      "name": "Inventory Router",
      "type": "workload",
      "health": "healthy",
      "observed_at": "2026-12-18T09:00:05Z"
    },
    {
      "id": "inventory-a",
      "name": "Inventory A",
      "type": "workload",
      "health": "unhealthy",
      "observed_at": "2026-12-18T09:00:05Z"
    }
  ],
  "edges": [
    {
      "source": "order-service",
      "target": "inventory-router",
      "relationship": "depends_on"
    },
    {
      "source": "inventory-router",
      "target": "inventory-a",
      "relationship": "routes_to"
    }
  ]
}
```

### 4.4 List Incidents
`GET /api/v1/incidents`

Optional query parameters:
- `status`: filter by canonical `IncidentStatus` (queries that single partition of `gsi-status-updated`).
- `root_service`: canonical affected-service filter (applied to the bounded query result set).
- `severity`: optional `LOW | MEDIUM | HIGH | CRITICAL` filter (applied to the bounded query result set; never triggers a table scan).
- `limit`: default `20`, minimum `1`, maximum `100`.
- `next_token`: opaque base64url continuation cursor returned by a previous page.

Because secondary filters (`root_service`, `severity`) apply strictly after bounded GSI `Query` retrieval, a filtered page may contain fewer than `limit` items while `next_token` is non-null.

Response (`200 OK`):
```json
{
  "incidents": [
    {
      "incident_id": "inc-001",
      "root_service": "inventory-a",
      "failure_type": "HIGH_LATENCY",
      "severity": "HIGH",
      "status": "RECOVERING",
      "blast_radius": ["inventory-router", "order-service"],
      "recovery_action_id": "act-001",
      "retry_count": 1,
      "detected_at": "2026-12-18T09:00:00Z",
      "updated_at": "2026-12-18T09:01:00Z",
      "resolved_at": null
    }
  ],
  "next_token": null
}
```

### 4.5 Retrieve One Incident (with Audit Timeline)
`GET /api/v1/incidents/{incident_id}`

Response (`200 OK`):
```json
{
  "incident": {
    "incident_id": "inc-001",
    "root_service": "inventory-a",
    "failure_type": "HIGH_LATENCY",
    "severity": "HIGH",
    "status": "VERIFYING",
    "blast_radius": ["inventory-router", "order-service"],
    "recovery_action_id": "act-001",
    "retry_count": 1,
    "summary": "Inventory A p95 latency and throttles exceeded threshold during flash sale",
    "detected_at": "2026-12-18T09:00:00Z",
    "updated_at": "2026-12-18T09:01:02Z",
    "resolved_at": null
  },
  "audit_logs": [
    {
      "audit_id": "audit-001",
      "incident_id": "inc-001",
      "action_id": "act-001",
      "actor": "recovery-worker",
      "operation": "UPDATE_INVENTORY_ROUTING",
      "occurred_at": "2026-12-18T09:01:02Z",
      "outcome": "SUCCEEDED",
      "details": {
        "previous_active_inventory": "inventory-a",
        "new_active_inventory": "inventory-b",
        "routing_version": 2
      }
    }
  ]
}
```

### 4.6 Retrieve Inventory Routing Configuration (Read-Only)
`GET /api/v1/routing/inventory`

Response (`200 OK`):
```json
{
  "config_id": "inventory-routing",
  "active_inventory": "inventory-b",
  "standby_inventory": "inventory-a",
  "targets": {
    "inventory-a": {
      "circuit_breaker_state": "OPEN",
      "failure_count": 5,
      "opened_at": "2026-12-18T09:01:00Z",
      "cooldown_until": "2026-12-18T09:03:00Z"
    },
    "inventory-b": {
      "circuit_breaker_state": "CLOSED",
      "failure_count": 0,
      "opened_at": null,
      "cooldown_until": null
    }
  },
  "cooldown_until": "2026-12-18T09:02:02Z",
  "version": 2,
  "updated_at": "2026-12-18T09:01:02Z",
  "updated_by": "recovery-worker",
  "reason": "Opened inventory-a breaker and failed over active route to healthy inventory-b"
}
```

### 4.7 Request Manual Recovery Action (Operator)
`POST /api/v1/recovery/actions`

Automated EventBridge recovery executes inside `Recovery Worker` without calling this endpoint.

> **Implementation dependency:** This endpoint is intentionally not implemented in Issue #16 until the Recovery Policy Engine (`#14`) and Recovery Worker (`#15`) workflow are merged, ensuring manual actions never bypass policy evaluation or safety guardrails.

Request:
```json
{
  "incident_id": "inc-001",
  "action_type": "INVENTORY_FAILOVER",
  "target_service": "inventory-b",
  "idempotency_key": "inc-001:INVENTORY_FAILOVER:manual-1"
}
```

Response (`202 Accepted`):
```json
{
  "action_id": "act-001",
  "incident_id": "inc-001",
  "status": "REQUESTED",
  "message": "Recovery action accepted for execution"
}
```

### 4.8 Retrieve Recovery Action Status
`GET /api/v1/recovery/actions/{action_id}`

Response (`200 OK`):
```json
{
  "action_id": "act-001",
  "incident_id": "inc-001",
  "policy_id": "pol-inventory-failover",
  "action_type": "INVENTORY_FAILOVER",
  "target_service": "inventory-b",
  "status": "SUCCEEDED",
  "attempt_number": 1,
  "idempotency_key": "inc-001:INVENTORY_FAILOVER:attempt-1",
  "requested_at": "2026-12-18T09:01:00Z",
  "started_at": "2026-12-18T09:01:00Z",
  "completed_at": "2026-12-18T09:01:02Z",
  "message": "Opened inventory-a circuit breaker, verified inventory-b health, and updated active_inventory to inventory-b",
  "suppression_reason": null
}
```

### 4.8.1 List Recovery Actions for an Incident
`GET /api/v1/incidents/{incident_id}/actions`

Optional query parameters: `limit` (default `20`, max `100`), `next_token`. Returns `404 NOT_FOUND` if `incident_id` does not exist. Queries `autorecover-recovery-actions` via `gsi-incident-id` (`PK: incident_id`, `SK: requested_at` descending) and exposes both execution attempts (`attempt_number >= 1`) and suppressed policy evaluations (`status: "REJECTED"`, `attempt_number: 0`, `suppression_reason`).

Response (`200 OK`):
```json
{
  "incident_id": "inc-001",
  "actions": [
    {
      "action_id": "act-001",
      "incident_id": "inc-001",
      "policy_id": "pol-inventory-failover",
      "action_type": "INVENTORY_FAILOVER",
      "target_service": "inventory-b",
      "status": "SUCCEEDED",
      "attempt_number": 1,
      "idempotency_key": "inc-001:INVENTORY_FAILOVER:attempt-1",
      "requested_at": "2026-12-18T09:01:00Z",
      "started_at": "2026-12-18T09:01:00Z",
      "completed_at": "2026-12-18T09:01:02Z",
      "message": "Opened inventory-a circuit breaker, verified inventory-b health, and updated active_inventory to inventory-b",
      "suppression_reason": null
    }
  ],
  "next_token": null
}
```

### 4.9 Retrieve Evaluation & Dashboard Metrics
`GET /api/v1/metrics`

Optional query parameters: `run_id`, `mode` (`BASELINE` | `AUTORECOVER`).

Response (`200 OK`):
```json
{
  "runs": [
    {
      "run_id": "run-baseline-001",
      "mode": "BASELINE",
      "started_at": "2026-12-18T08:50:00Z",
      "completed_at": "2026-12-18T08:55:00Z",
      "traffic_profile": {
        "generator": "local-asyncio-httpx",
        "requests_per_second": 40,
        "duration_seconds": 300,
        "total_requests": 12000,
        "initial_stock_per_sku": 15000
      },
      "fault_scenario": {
        "target_service": "inventory-a",
        "fault_type": "CONCURRENCY_THROTTLE_LATENCY",
        "injected_at": "2026-12-18T08:50:30Z"
      },
      "mttd_seconds": 4.5,
      "mttr_seconds": null,
      "checkout_success_rate": 0.42,
      "failed_orders": 116,
      "p50_latency_ms": 920.0,
      "p95_latency_ms": 2850.0,
      "service_availability": 0.55,
      "recovery_success_rate": 0.0,
      "blast_radius_count": 2
    },
    {
      "run_id": "run-autorecover-001",
      "mode": "AUTORECOVER",
      "started_at": "2026-12-18T09:00:00Z",
      "completed_at": "2026-12-18T09:05:00Z",
      "traffic_profile": {
        "generator": "local-asyncio-httpx",
        "requests_per_second": 40,
        "duration_seconds": 300,
        "total_requests": 12000,
        "initial_stock_per_sku": 15000
      },
      "fault_scenario": {
        "target_service": "inventory-a",
        "fault_type": "CONCURRENCY_THROTTLE_LATENCY",
        "injected_at": "2026-12-18T09:00:30Z"
      },
      "mttd_seconds": 4.2,
      "mttr_seconds": 12.8,
      "checkout_success_rate": 0.96,
      "failed_orders": 8,
      "p50_latency_ms": 145.0,
      "p95_latency_ms": 410.0,
      "service_availability": 0.99,
      "recovery_success_rate": 1.0,
      "blast_radius_count": 2
    }
  ]
}
```

### 4.10 Optional Flash-Sale Simulation Trigger *(Optional for MVP)*
`POST /api/v1/simulations/flash-sale`

Primary flash-sale traffic is generated by the local Python `asyncio` + `httpx` script. If the dashboard exposes a trigger button, it uses this contract:

Request:
```json
{
  "mode": "AUTORECOVER",
  "requests_per_second": 40,
  "duration_seconds": 300
}
```

Response (`202 Accepted`):
```json
{
  "run_id": "run-autorecover-001",
  "status": "STARTED",
  "message": "Flash-sale evaluation run initiated"
}
```
### 4.11 Proposed Fault Injection Control API (Simulator Admin)

**Status: Proposed contract — pending Control Plane implementation and deployment.**

This endpoint is intended to allow the Flash Sale Simulator to activate and deactivate controlled faults against workload services during simulation runs.

The endpoint is referenced by the simulator implementation but is **not currently implemented or deployed** in the Control Plane or `infrastructure/template.yaml`.

The request and response formats below define the expected integration contract. They do not imply that the endpoint or its underlying storage mechanism currently exists.

**Endpoint:**

`POST /api/v1/simulation/faults`

**Authentication:**

- Header: `X-Admin-Api-Key: <secret>`
- Requests must be authenticated using an administrative API key.
- The API key must not be exposed in frontend/browser code.

**Activation Request:**

The simulator sends this request to activate a fault:

```json
{
  "run_id": "sim-run-12345",
  "target_service": "inventory-a",
  "fault_type": "LATENCY",
  "enabled": true,
  "delay_ms": 3000,
  "duration_seconds": 60
}
```

Supported fault types:

| Fault type | Additional field | Description |
|---|---|---|
| `LATENCY` | `delay_ms` | Adds artificial latency to requests |
| `UNAVAILABLE` | None | Simulates service unavailability |
| `ERROR_RATE` | `error_rate` | Configures the proportion of requests that should fail |

Supported targets: `inventory-a`, `inventory-b`.

For `ERROR_RATE`, the `error_rate` field must be greater than `0` and at most `1`.

**Activation Response (`200 OK`):**

```json
{
  "version": 3
}
```

The returned version identifies the fault configuration version and is required for conditional cleanup.

**Deactivation Request:**

After traffic generation, the simulator attempts to deactivate the fault:

```json
{
  "run_id": "sim-run-12345",
  "target_service": "inventory-a",
  "enabled": false,
  "version": 3
}
```

The backend must validate the `run_id` and `version` before applying the update. A stale version or mismatched run must not deactivate a newer simulation's fault configuration.

**Deactivation Response (`200 OK`):**

```json
{
  "version": 4
}
```

**Expected Error Responses:**

| HTTP Status | Meaning |
|---|---|
| `400` | Invalid fault configuration |
| `401` | Missing or invalid admin API key |
| `403` | Caller is not authorized |
| `409` | Configuration version conflict or stale simulation run |
| `422` | Request schema validation failure |
| `500` | Unexpected server-side failure |

Error responses must follow the unified HTTP error envelope defined in Section 3.

**Implementation Notes:**

- Fault activation and deactivation must be scoped to a simulation `run_id`.
- Configuration updates must use version-aware conditional updates to prevent stale cleanup requests from modifying newer simulation configurations.
- The backend must enforce the configured fault duration and define safe cleanup behaviour if a simulator process terminates unexpectedly.
- The underlying persistence mechanism and workload-side fault application mechanism remain implementation responsibilities of the Control Plane and Workload API owners.

**Integration Status:** Pending implementation, deployment, and coordination with the Control Plane and Workload API owners.
---

## 5. Workload Public HTTP Endpoints (`Order Service`)

### 5.1 Order Service Health Check
`GET /health`

Response (`200 OK`):
```json
{
  "status": "healthy",
  "service": "order-service",
  "timestamp": "2026-12-18T09:00:05Z"
}
```

### 5.2 Create Checkout Order
`POST /api/v1/checkout`

**Semantics:** Returns `202 Accepted` with `status: "PENDING_PAYMENT"`. This indicates the order was validated, inventory was reserved, and the payment job was queued to SQS — **not** that payment succeeded. Callers poll `GET /api/v1/orders/{order_id}` for eventual payment completion.

Request:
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

Response (`202 Accepted`):
```json
{
  "order_id": "order-a1b2c3d4",
  "status": "PENDING_PAYMENT",
  "reservation_id": "res-order-a1b2c3d4",
  "message": "Order accepted for asynchronous payment processing"
}
```

### 5.3 Retrieve Order & Payment Status
`GET /api/v1/orders/{order_id}`

Response (`200 OK`):
```json
{
  "order_id": "order-a1b2c3d4",
  "customer_id": "customer-001",
  "status": "PAID",
  "reservation_id": "res-order-a1b2c3d4",
  "items": [
    {
      "sku": "SKU-123",
      "quantity": 2
    }
  ],
  "created_at": "2026-12-18T09:01:05Z",
  "updated_at": "2026-12-18T09:01:08Z"
}
```

---

## 6. Internal Workload Lambda Contracts (Direct `boto3` Invoke)

Internal workload Lambdas (`Inventory Router`, `Inventory A`, `Inventory B`, `Payment Service`) are invoked via AWS IAM-authenticated Lambda invocations (`lambda:InvokeFunction`), **not** exposed via public API Gateway routes.

### 6.1 Reserve Inventory (`Order Service` → `Inventory Router` → `Inventory A/B`)

Invoke Payload (`operation: "reserve"`):
```json
{
  "operation": "reserve",
  "order_id": "order-a1b2c3d4",
  "items": [
    {
      "sku": "SKU-123",
      "quantity": 2
    }
  ],
  "idempotency_key": "order-a1b2c3d4-reservation"
}
```

Success Response (`status_code: 200`):
```json
{
  "status_code": 200,
  "body": {
    "reservation_id": "res-order-a1b2c3d4",
    "status": "RESERVED",
    "items": [
      {
        "sku": "SKU-123",
        "quantity": 2
      }
    ]
  }
}
```

Error Response (`status_code: 409` or `503`): uses the Section 3 error envelope under `body`:
```json
{
  "status_code": 503,
  "body": {
    "error": {
      "code": "SERVICE_UNAVAILABLE",
      "message": "Circuit breaker is OPEN for inventory-a",
      "request_id": "req-003",
      "details": {
        "service": "inventory-a"
      }
    }
  }
}
```

### 6.2 Release Reservation (`Order Service` → `Inventory Router` → `Inventory A/B`)

Invoke Payload (`operation: "release"`):
```json
{
  "operation": "release",
  "reservation_id": "res-order-a1b2c3d4",
  "idempotency_key": "order-a1b2c3d4-release"
}
```

Success Response (`status_code: 200`):
```json
{
  "status_code": 200,
  "body": {
    "reservation_id": "res-order-a1b2c3d4",
    "status": "RELEASED"
  }
}
```

### 6.3 Internal Lambda Health Check (`Recovery Worker` → `Inventory B` / `Inventory Router` / `Payment Service`)

Invoke Payload (`operation: "health_check"`):
```json
{
  "operation": "health_check"
}
```

Success Response (`status_code: 200`):
```json
{
  "status_code": 200,
  "body": {
    "status": "healthy",
    "service": "inventory-b",
    "timestamp": "2026-12-18T09:01:01Z"
  }
}
```

---

## 7. EventBridge → Recovery Worker Integration (Non-HTTP)

CloudWatch alarms emit `CloudWatch Alarm State Change` events via Amazon EventBridge (`source: "aws.cloudwatch"`, `detail.state.value: "ALARM"`).

Example incoming payload (subset):
```json
{
  "id": "eb-12345678",
  "source": "aws.cloudwatch",
  "detail-type": "CloudWatch Alarm State Change",
  "time": "2026-12-18T09:00:00Z",
  "detail": {
    "alarmName": "autorecover-inventory-a-high-latency",
    "state": {
      "value": "ALARM",
      "reason": "Threshold Crossed: p95 latency exceeded 1500ms"
    },
    "previousState": {
      "value": "OK"
    }
  }
}
```

Only `Recovery Worker` consumes these events, normalizing them into `NormalisedIncidentEvent` (`docs/schemas.md` Section 5) and ignoring duplicate deliveries safely.
