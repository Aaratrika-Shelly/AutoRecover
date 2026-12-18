# AutoRecover — MVP Architecture & Component Boundaries

**Issue:** `Aaratrika-Shelly/AutoRecover#2` — Define shared architecture contracts  
**Status:** Updated MVP Contract (v1.1 — Addressing PR #7 Review Feedback)  
**Authoritative Baseline:** `Aaratrika-Shelly/AutoRecover` `main` (`README.md`)

---

## 1. Purpose and Scope

AutoRecover is an autonomous, dependency-aware recovery control plane for distributed applications. Instead of only raising alerts when a service degrades, it detects failures, analyses service dependencies and blast radius, selects a bounded recovery policy, executes remediation, verifies end-to-end application recovery, and reports measurable outcomes.

This document defines the MVP architecture, component responsibilities, service boundaries, data ownership, and safety guardrails for the flash-sale e-commerce demonstration. Internal implementation details of individual services are excluded unless they cross a service, Lambda, queue, or DynamoDB boundary.

---

## 2. Core Architectural Principles

1. **Strict Separation of Workload Plane and Control Plane:** The Workload Plane processes e-commerce checkout operations. The Control Plane observes health, analyses blast radius, and executes recovery actions independently.
2. **Contracts Before Implementation:** Services interact solely through documented HTTP APIs, Lambda invocation payloads, EventBridge events, SQS messages, and DynamoDB schemas defined in `docs/schemas.md` and `docs/api-contracts.md`.
3. **Application-Level Recovery Verification:** Updating routing configuration alone does not close an incident. Recovery must be verified through normal checkout-path and health checks before marking an incident `RECOVERED`.
4. **Deterministic, Guardrailed Automation:** Recovery decisions use deterministic policy rules protected by per-target circuit breakers, target health checks, retry limits, cooldown periods, optimistic concurrency, recovery locks, and idempotency keys.
5. **Minimal Serverless MVP:** Components run on AWS serverless primitives (`API Gateway`, `AWS Lambda`, `DynamoDB`, `SQS`, `CloudWatch`, `EventBridge`, `AWS SAM`, `AWS Amplify`).

---

## 3. System Context & Component Responsibilities

### 3.1 Dual-Plane Topology

```mermaid
flowchart TB
    subgraph WP["Workload Plane (E-Commerce Checkout)"]
        U["Users / Local asyncio+httpx Load Generator"] --> APIGW_W["Amazon API Gateway (Workload)"]
        APIGW_W --> OS["Order Service (Lambda)"]
        OS -->|"Lambda Invoke (boto3)"| IR["Inventory Router (Lambda)"]
        IR -->|"Lambda Invoke (Active)"| IA["Inventory A (Primary Lambda)"]
        IR -.->|"Lambda Invoke (Failover)"| IB["Inventory B (Warm Standby Lambda)"]
        IA --> DDB_W["Workload DynamoDB Tables"]
        IB --> DDB_W
        OS --> DDB_W
        OS --> SQS["Amazon SQS (Payment Queue)"]
        SQS --> PS["Payment Service (Lambda)"]
        PS --> DDB_W
    end

    subgraph OBS["Observability & Event Bus"]
        IA -.->|"Metrics, Logs, Throttles"| CW["Amazon CloudWatch"]
        OS -.->|"Metrics, Logs, Timeouts"| CW
        PS -.->|"Queue / Processing Metrics"| CW
        CW -->|"Alarm State Changes"| EB["Amazon EventBridge"]
    end

    subgraph CP["Control Plane (AutoRecover)"]
        EB -->|"Trigger"| RW["Recovery Worker (Lambda + Boto3)"]
        RW -->|"Shared Python Modules"| LIB["Dependency Analysis (NetworkX) + Policy Engine + Incident Manager"]
        RW -->|"Lambda Invoke (health_check)"| IB
        RW -->|"Conditional Routing, Locks & State Writes"| DDB_C["Control-Plane DynamoDB Tables"]
        DDB_C -.->|"ConsistentRead=True on Every Request"| IR
        DASH["Dashboard (Next.js + React Flow on AWS Amplify)"] -->|"Server-Side API Proxy"| APIGW_C["Amazon API Gateway (Control Plane)"]
        APIGW_C --> FAPI["FastAPI Recovery API (Python + Mangum)"]
        FAPI -->|"Read State / Graph / Metrics"| DDB_C
        FAPI -->|"Shared Graph / Policy Modules"| LIB
    end
```

### 3.2 Workload Plane Components

| Component | Responsibility |
|---|---|
| **Amazon API Gateway (Workload)** | Public HTTP ingress for `POST /api/v1/checkout`, `GET /api/v1/orders/{order_id}`, and `Order Service` `GET /health`. Does **not** expose internal `Inventory Router` or `Inventory A/B` Lambdas. |
| **Order Service (Lambda)** | Validates checkout requests, claims idempotency keys atomically via `autorecover-idempotency`, invokes `Inventory Router` via `boto3`, persists orders in `autorecover-orders`, enqueues `SQSPaymentJob` to Amazon SQS, and runs compensation if persistence or SQS enqueueing fails. |
| **Inventory Router (Lambda)** | Internal Lambda invoked by `Order Service` via `boto3`. Reads `autorecover-routing-config` with **`ConsistentRead=True`** on every request, checks `targets[active_inventory].circuit_breaker_state`, and invokes the active inventory Lambda (`inventory-a` or `inventory-b`). |
| **Inventory A (Primary Lambda)** | Primary inventory service handling normal traffic with constrained Lambda reserved concurrency to make flash-sale overload reproducible. |
| **Inventory B (Warm Standby Lambda)** | Deployed warm-standby inventory Lambda sharing authoritative stock in DynamoDB. *(Deployed without Lambda Provisioned Concurrency to avoid cost.)* |
| **Workload DynamoDB Tables** | Separate per-entity tables for authoritative stock (`autorecover-inventory`), reservations (`autorecover-reservations`), orders (`autorecover-orders`), and checkout idempotency (`autorecover-idempotency`). |
| **Amazon SQS (Standard Queue)** | Decouples synchronous checkout acceptance from asynchronous payment processing. |
| **Payment Service (Lambda)** | Consumes payment jobs from SQS idempotently (keyed on `order_id`), transitions order status (`PENDING_PAYMENT → PAID` or `PAYMENT_FAILED`), and confirms reservations (`RESERVED → CONFIRMED`). |

### 3.3 Control Plane Components

| Component | Responsibility |
|---|---|
| **Amazon CloudWatch** | Collects workload metrics (concurrent executions, throttles, errors, p50/p95 latency), logs, and evaluates alarms. |
| **Amazon EventBridge** | Routes CloudWatch Alarm State Change events directly to the `Recovery Worker` Lambda. |
| **Recovery Worker (Lambda + Boto3)** | **Owns the automated recovery loop.** Normalizes incoming EventBridge events, enforces service-level recovery locks, manages incident transitions, invokes **NetworkX Dependency Analysis** and **Recovery Policy Engine** as shared Python modules, invokes `Inventory B` health checks via Lambda, updates per-target circuit breakers and routing config conditionally, verifies recovery, and appends audit logs. |
| **Dependency Analysis (NetworkX)** | Shared Python module modeling the directed service dependency graph (`source` depends on `target`) and computing blast radius via **reverse graph traversal** (`nx.ancestors(G, root_service)`). |
| **Recovery Policy Engine** | Shared Python module matching failure conditions and blast radius against deterministic policies (`autorecover-policies`) and guardrails. |
| **Incident Manager** | Shared module managing conditional state transitions and persistence in `autorecover-incidents`. |
| **FastAPI Recovery API (Python + Mangum)** | **Dashboard-facing and operator HTTP API** behind Control-Plane API Gateway. Serves read endpoints (services, graph, incidents, routing config, actions, evaluation metrics) and authenticated operator actions. Does not sit on the automated EventBridge recovery path. |
| **Control-Plane DynamoDB Tables** | Separate per-entity tables for routing configuration, incidents, policies, append-only audit logs, and evaluation runs. |
| **Dashboard (Next.js + React Flow)** | Deployed on AWS Amplify; visualizes service topology, health, blast radius, incident timelines, active routing, and comparative evaluation metrics. Server-side Next.js routes attach control-plane credentials without exposing keys in browser bundles. |

---

## 4. Core Communication Flows

### 4.1 Synchronous Checkout, Idempotency, Compensation & Async Payment

1. Client sends `POST /api/v1/checkout` with `customer_id`, `items`, and `idempotency_key` to `Order Service`.
2. **Atomic Idempotency Claim:** `Order Service` computes a canonical SHA-256 `request_hash` and executes a conditional `PutItem` on `autorecover-idempotency` (`attribute_not_exists(idempotency_lookup)`, `status: "IN_PROGRESS"`).
   - If the key already exists, `Order Service` reads it with `ConsistentRead=True`:
     - Different `request_hash` → return `409 IDEMPOTENCY_CONFLICT`.
     - `status == "IN_PROGRESS"` → return `409 STATE_CONFLICT`.
     - `status == "COMPLETED"` → fetch order and return `202 Accepted` idempotent replay.
     - `status == "FAILED"` → re-claim via conditional update (`status = :failed`) or return `409 STATE_CONFLICT` if a new key is required.
3. **Inventory Reservation:** `Order Service` invokes `Inventory Router` via AWS Lambda (`operation: "reserve"`).
4. **Strongly Consistent Routing & Per-Target Breaker Check:** `Inventory Router` reads `autorecover-routing-config` with `ConsistentRead=True`.
   - It inspects `targets[active_inventory].circuit_breaker_state`. If `OPEN`, it fails fast with `SERVICE_UNAVAILABLE` (`503`).
   - Otherwise, it invokes the `active_inventory` Lambda (`inventory-a` or `inventory-b`).
5. **Atomic Stock Deduction:** The active inventory Lambda executes a DynamoDB `TransactWriteItems` call that atomically:
   - Checks `available_qty >= quantity`, decrements `available_qty`, and increments `reserved_qty` in `autorecover-inventory`.
   - Conditionally creates the `RESERVED` record in `autorecover-reservations` (`attribute_not_exists(reservation_id)`), making retries idempotent.
6. **Order Persistence & Async Enqueue:** `Order Service` writes the order (`status: "PENDING_PAYMENT"`) to `autorecover-orders`, marks `autorecover-idempotency` as `COMPLETED`, and sends `SQSPaymentJob` to Amazon SQS, returning `202 Accepted` with `order_id`.
7. **Compensation & Failure Handling (Non-Atomic Safeguard):**
   - If **order persistence** or **SQS enqueueing** fails after inventory was reserved, `Order Service` invokes `Inventory Router` (`operation: "release"`) with bounded retries (e.g., up to 2 quick retries). `release` is idempotent via conditional `TransactWriteItems` (`RESERVED → RELEASED`).
   - If compensation succeeds: update order (if already persisted) to `CANCELLED`, mark `autorecover-idempotency` as `FAILED`, and return `503 SERVICE_UNAVAILABLE`.
   - If compensation **also fails** after order persistence succeeded: mark order `COMPENSATION_PENDING` (recording `compensation_error`), mark `autorecover-idempotency` as `FAILED`, emit a CloudWatch error log/metric for reconciliation, and return `500 INTERNAL_SERVER_ERROR` with `request_id`.
8. **Idempotent Async Payment:** `Payment Service` consumes `SQSPaymentJob` from SQS Standard (at-least-once delivery). It processes payment keyed by `order_id`, conditionally updates `autorecover-orders` (`status = :pending → PAID` or `PAYMENT_FAILED`), and transitions `autorecover-reservations` (`RESERVED → CONFIRMED`, decrementing `reserved_qty`). Duplicate SQS deliveries where status is no longer `PENDING_PAYMENT` are safely ignored.

### 4.2 Autonomous Detection, Diagnosis, Recovery & Verification Flow

```mermaid
sequenceDiagram
    autonumber
    participant WL as Workload (Inventory A / Order)
    participant CW as Amazon CloudWatch
    participant EB as Amazon EventBridge
    participant RW as Recovery Worker (Lambda)
    participant MOD as Shared Modules (NetworkX + Policy + Incident)
    participant DDB as Control-Plane DynamoDB
    participant IB as Inventory B (Warm Standby)
    participant IR as Inventory Router

    WL->>CW: Emit latency, throttles, errors, concurrent executions
    CW->>EB: Publish Alarm State Change (ALARM)
    EB->>RW: Invoke Recovery Worker
    RW->>RW: Normalise to NormalisedIncidentEvent & deduplicate
    RW->>DDB: Acquire service recovery lock (active_incident_id, lock_expires_at)
    RW->>MOD: Create incident (DETECTED -> DIAGNOSING) & compute reverse NetworkX blast radius
    MOD->>DDB: Conditional write to autorecover-incidents
    RW->>MOD: Evaluate Recovery Policy & guardrails (max_retries, cooldown)
    MOD-->>RW: Selected action (INVENTORY_FAILOVER, act-001)
    RW->>DDB: 1. Conditional update: set targets["inventory-a"].circuit_breaker_state = OPEN
    RW->>IB: 2. Lambda invoke {"operation": "health_check"}
    IB-->>RW: {"status": "healthy"}
    RW->>DDB: 3. Conditional update (version + 1): active_inventory = inventory-b, targets["inventory-b"] = CLOSED, release lock
    RW->>DDB: Append audit record & transition incident -> VERIFYING
    IR->>DDB: Read routing config (ConsistentRead=True) on next request
    IR->>IB: Invoke Inventory B Lambda
    RW->>WL: Run verification checks (Inventory B health_check + checkout path)
    WL-->>RW: Verification criteria pass
    RW->>DDB: Conditional update incident -> RECOVERED & append audit record
```

### 4.3 Ordered Failover & Unhealthy Standby Behaviour

The recovery sequence enforces a strict order of operations:
1. **Acquire Service Lock:** Prevent concurrent `Recovery Worker` instances from racing on the same target service.
2. **Open Primary Breaker First:** Set `targets["inventory-a"].circuit_breaker_state = "OPEN"` so failing checkout requests fail fast rather than piling onto an overloaded Lambda.
3. **Health-Check Standby (`inventory-b`):** Invoke `Inventory B` Lambda with `{"operation": "health_check"}`.
4. **Conditional Route Flip vs. Safe Escalation:**
   - **Standby Healthy:** Update `active_inventory = "inventory-b"`, `standby_inventory = "inventory-a"`, leave `targets["inventory-a"].circuit_breaker_state = "OPEN"`, keep `targets["inventory-b"].circuit_breaker_state = "CLOSED"`, set `cooldown_until`, release lock, and transition incident to `VERIFYING`.
   - **Standby Unhealthy:** Do **not** switch `active_inventory` to an unhealthy target. Keep `inventory-a` `OPEN`, release lock, mark `RecoveryAction` `REJECTED`, transition incident to `MANUAL_INTERVENTION_REQUIRED`, and log the audit record.

---

## 5. Data & Component Ownership Boundaries

- **Separate Per-Entity DynamoDB Tables (Confirmed MVP Decision):** Workload data (`inventory`, `reservations`, `orders`, `idempotency`) and Control-Plane data (`routing-config`, `incidents`, `policies`, `audit-logs`, `evaluation-runs`) live in dedicated tables with least-privilege IAM access.
- **Router Transport (Confirmed MVP Decision):** `Order Service → Inventory Router → Inventory A/B` and `Recovery Worker → Inventory B` health checks communicate via **direct AWS Lambda invocation (`boto3`)** using the schemas in `docs/schemas.md` and `docs/api-contracts.md`. Internal Lambdas are never exposed on public API Gateway routes.
- **Audit Log Semantics:** `autorecover-audit-logs` is written **append-only** (no application updates or deletes).
- **Flash-Sale Load Generation:** Baseline and AutoRecover traffic bursts are driven primarily by a **local Python `asyncio` + `httpx` script** targeting the public Workload API Gateway using identical initial inventory, traffic profile, fault scenario, and duration. An optional dashboard trigger endpoint (`POST /api/v1/simulations/flash-sale`) is documented in `docs/api-contracts.md` for demo convenience.

---

## 6. Reliability, Concurrency & Safety Guardrails

1. **Per-Target Circuit Breakers:** Opening `inventory-a` isolates the degraded service while `inventory-b` remains `CLOSED`.
2. **Pre-Failover Health Checks:** Standby health must pass before switching `active_inventory`.
3. **Optimistic Concurrency & Service Locks:** `autorecover-routing-config` uses `version`-based conditional writes plus `active_incident_id` / `lock_expires_at` to prevent concurrent `Recovery Worker` overwrites.
4. **Conditional Incident Transitions:** `IncidentManager` enforces valid state transitions via DynamoDB `ConditionExpression` (`status = :expected_status`).
5. **Retry Limits, Cooldowns & Idempotency:** Policies bound `max_retries` and `cooldown_seconds`; each retry generates a new `RecoveryAction` with an `attempt_number` and unique `idempotency_key`.
6. **Verification Gate:** `ExecutionResult.status == "SUCCEEDED"` moves an incident to `VERIFYING`; only passing verification transitions it to `RECOVERED`.
