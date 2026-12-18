# AutoRecover — API & Event Integration Contracts

**Issue:** `Aaratrika-Shelly/AutoRecover#2` — Define shared architecture contracts  
**Status:** Proposed MVP Contract (v1.0 Draft for 4-Contributor Sign-Off)  
**Authoritative Baseline:** `Aaratrika-Shelly/AutoRecover` `main` (`README.md`)

---

## 1. General HTTP Conventions

- **Control-Plane Base Path:** `/api/v1`
- **Workload Public Base Path:** `/api/v1` (plus `/health` for direct service health probes)
- **Workload Internal Base Path:** `/internal/v1`
- **Content-Type:** `application/json`
- **Field Naming & Timestamps:** `snake_case` JSON properties; UTC ISO 8601 / RFC 3339 timestamps.
- **No Sensitive Data:** Responses must never expose stack traces, credentials, tokens, or payment-card details.

---

## 2. Unified Error Envelope (All Services)

Both Control-Plane (`FastAPI Recovery API`) and Workload (`Order Service`, `Inventory Router`, `Inventory A/B`) endpoints must return errors using this envelope (do not return FastAPI's default `{"detail": ...}` shape directly):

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
| `400` | `BAD_REQUEST` | Malformed JSON or invalid query/path parameter |
| `401` | `UNAUTHORIZED` | Authentication missing or invalid |
| `403` | `FORBIDDEN` | Caller lacks permission |
| `404` | `NOT_FOUND` | Incident, order, reservation, or service ID not found |
| `409` | `INSUFFICIENT_INVENTORY`, `IDEMPOTENCY_CONFLICT`, `STATE_CONFLICT` | Stock shortage, idempotency hash mismatch, or stale routing version |
| `422` | `VALIDATION_ERROR` | Syntactically valid JSON that fails schema validation |
| `429` | `RATE_LIMITED` | Rate limit or concurrency throttle exceeded |
| `500` | `INTERNAL_SERVER_ERROR` | Unexpected server error |
| `503` | `SERVICE_UNAVAILABLE` | Required dependency unavailable or circuit breaker open |

---

## 3. Control-Plane HTTP Endpoints (Dashboard & Operator)

### 3.1 Control-Plane Health Check
`GET /api/v1/health`

Response (`200 OK`):
```json
{
  "status": "healthy",
  "service": "autorecover-api",
  "timestamp": "2026-12-18T09:00:00Z"
}
```

### 3.2 List Services & Latest Health
`GET /api/v1/services`

Response (`200 OK`):
```json
{
  "services": [
    {
      "id": "order-service",
      "name": "Order Service",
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

### 3.3 Retrieve Dependency Graph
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

### 3.4 List Incidents
`GET /api/v1/incidents`

Optional query parameters: `status`, `service_id`, `limit` (default `20`), `next_token` (opaque DynamoDB cursor).

Response (`200 OK`):
```json
{
  "incidents": [
    {
      "incident_id": "inc-001",
      "affected_service": "inventory-a",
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

### 3.5 Retrieve One Incident (with Audit Timeline)
`GET /api/v1/incidents/{incident_id}`

Response (`200 OK`):
```json
{
  "incident": {
    "incident_id": "inc-001",
    "affected_service": "inventory-a",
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

### 3.6 Retrieve Inventory Routing Configuration (Read-Only)
`GET /api/v1/routing/inventory`

Response (`200 OK`):
```json
{
  "config_id": "inventory-routing",
  "active_inventory": "inventory-b",
  "standby_inventory": "inventory-a",
  "circuit_breaker_state": "CLOSED",
  "failure_count": 0,
  "cooldown_until": "2026-12-18T09:02:02Z",
  "version": 2,
  "updated_at": "2026-12-18T09:01:02Z",
  "updated_by": "recovery-worker",
  "reason": "Failover after inventory-a became unhealthy"
}
```

### 3.7 Request Manual Recovery Action (Operator)
`POST /api/v1/recovery/actions`

Note: Automated EventBridge recovery runs directly inside `Recovery Worker` without calling this HTTP endpoint. This endpoint supports optional operator-initiated actions.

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

### 3.8 Retrieve Evaluation & Dashboard Metrics
`GET /api/v1/metrics`

Optional query parameter: `run_id` or `mode` (`BASELINE` | `AUTORECOVER`).

Response (`200 OK`):
```json
{
  "runs": [
    {
      "run_id": "run-baseline-001",
      "mode": "BASELINE",
      "started_at": "2026-12-18T08:50:00Z",
      "completed_at": "2026-12-18T08:55:00Z",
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

---

## 4. Workload Service Interfaces

### 4.1 Workload Health Check Contract (All Workload Services)
`GET /health`

Implemented by `Order Service`, `Inventory Router`, `Inventory A`, `Inventory B`, and `Payment Service` for pre-failover health checks and post-recovery verification.

Response (`200 OK`):
```json
{
  "status": "healthy",
  "service": "inventory-b",
  "timestamp": "2026-12-18T09:00:05Z"
}
```

### 4.2 Order Service — Checkout
`POST /api/v1/checkout`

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

Accepted Response (`202 Accepted` — asynchronous payment via SQS):
```json
{
  "order_id": "order-a1b2c3d4",
  "status": "PENDING_PAYMENT",
  "reservation_id": "res-987654",
  "message": "Order accepted; payment processing queued"
}
```

Key error responses (using Section 2 envelope):
- `409 INSUFFICIENT_INVENTORY` — Requested stock unavailable.
- `409 IDEMPOTENCY_CONFLICT` — `(customer_id, idempotency_key)` reused with different `request_hash`.
- `422 VALIDATION_ERROR` — Invalid `sku`, non-positive `quantity`, or empty `items`.
- `503 SERVICE_UNAVAILABLE` — Inventory Router / active inventory / SQS unavailable or circuit breaker open.

### 4.3 Inventory Router — Reserve Inventory (Internal)
`POST /internal/v1/inventory/reservations`

Request:
```json
{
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

Success Response (`200 OK`):
```json
{
  "reservation_id": "res-987654",
  "status": "RESERVED",
  "items": [
    {
      "sku": "SKU-123",
      "quantity": 2
    }
  ]
}
```

The `Inventory Router` must return the exact same contract regardless of whether `Inventory A` or `Inventory B` fulfilled the reservation.

### 4.4 Inventory Router — Release Reservation (Compensation)
`POST /internal/v1/inventory/reservations/{reservation_id}/release`

Used when order persistence or SQS enqueue fails after inventory reservation succeeds.

Success Response (`200 OK`):
```json
{
  "reservation_id": "res-987654",
  "status": "RELEASED"
}
```

---

## 5. EventBridge → Recovery Worker Integration (Non-HTTP)

CloudWatch alarms emit AWS `CloudWatch Alarm State Change` events via Amazon EventBridge (`detail-type: "CloudWatch Alarm State Change"`, `source: "aws.cloudwatch"`, `detail.state.value: "ALARM"`).

Example incoming AWS EventBridge payload (subset):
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

**Integration Rules:**
1. Only `Recovery Worker` consumes EventBridge alarm events (never `Order Service` or `frontend/`).
2. `Recovery Worker` maps the alarm name/metadata to a `NormalisedIncidentEvent` (`docs/schemas.md` Section 5).
3. Duplicate EventBridge deliveries are ignored safely via `deduplication_key` and action `idempotency_key`.
4. Unmapped or malformed alarm events are logged without crashing the worker or mutating routing config.

---

## 6. Contract Ownership Matrix

| Contract | Confirming Owner(s) |
|---|---|
| `POST /api/v1/checkout`, `autorecover-orders`, `SQSPaymentJob` | Workload / Order Service Owner |
| Inventory Router reservation/release & `autorecover-inventory` / `autorecover-reservations` | Inventory Services Owner |
| `autorecover-routing-config` & circuit-breaker behaviour | Inventory Router + Recovery Worker Owners |
| `NormalisedIncidentEvent`, `IncidentRecord`, `RecoveryPolicy`, `RecoveryAction`, `AuditRecord` | Control-Plane Owner |
| `ServiceNode`, `DependencyGraph`, `/api/v1/*` Dashboard APIs, `EvaluationRunMetrics` | Control-Plane + Frontend Owners |
| CloudWatch Alarms & EventBridge Rules | Infrastructure + Recovery Worker Owners |
