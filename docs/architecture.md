# AutoRecover — MVP Architecture & Component Boundaries

**Issue:** `Aaratrika-Shelly/AutoRecover#2` — Define shared architecture contracts  
**Status:** Proposed MVP Contract (v1.0 Draft for 4-Contributor Sign-Off)  
**Authoritative Baseline:** `Aaratrika-Shelly/AutoRecover` `main` (`README.md`)

---

## 1. Purpose and Scope

AutoRecover is an autonomous, dependency-aware recovery control plane for distributed applications. Instead of only raising alerts when a service degrades, it detects failures, analyses service dependencies and blast radius, selects a bounded recovery policy, executes remediation, verifies end-to-end application recovery, and reports measurable outcomes.

This document defines the MVP architecture, component responsibilities, service boundaries, data ownership, and safety guardrails for the flash-sale e-commerce demonstration. Implementation details internal to individual services are intentionally excluded unless they cross a service or storage boundary.

### Requirement Classification

Throughout the `docs/` contracts, items are distinguished as:
- **Confirmed Baseline:** Directly specified in `README.md` (`main`), Issue #2, or maintainer review feedback.
- **Proposed MVP Decision:** Concrete contract choices proposed to resolve open integration gaps for MVP.
- **Open Team Decision:** Items explicitly flagged in Section 8 for sign-off by all four contributors (`Aaratrika-Shelly`, `null-dreams`, `Musashisword163`, `Venaya-16`).

---

## 2. Core Architectural Principles

1. **Strict Separation of Workload Plane and Control Plane** *(Confirmed Baseline)*  
   The Workload Plane processes e-commerce checkout operations. The Control Plane observes health, analyses blast radius, and executes recovery actions independently.
2. **Contracts Before Implementation** *(Confirmed Baseline)*  
   Services interact solely through documented HTTP APIs, event payloads, SQS messages, and DynamoDB schemas defined in `docs/schemas.md` and `docs/api-contracts.md`.
3. **Application-Level Recovery Verification** *(Confirmed Baseline)*  
   Updating infrastructure or routing configuration alone does not close an incident. Recovery must be verified through normal checkout-path requests before marking an incident `RECOVERED`.
4. **Deterministic, Guardrailed Automation** *(Confirmed Baseline)*  
   MVP recovery decisions use deterministic policy rules protected by target health checks, retry limits, cooldown periods, optimistic concurrency, and idempotency keys.
5. **Minimal Serverless MVP** *(Confirmed Baseline)*  
   Components run on AWS serverless primitives (`API Gateway`, `AWS Lambda`, `DynamoDB`, `SQS`, `CloudWatch`, `EventBridge`, `AWS SAM`, `AWS Amplify`).

---

## 3. System Context & Component Responsibilities

### 3.1 Dual-Plane Topology

```mermaid
flowchart TB
    subgraph WP["Workload Plane (E-Commerce Checkout)"]
        U["Users / Load Generator"] --> APIGW_W["Amazon API Gateway"]
        APIGW_W --> OS["Order Service (Lambda)"]
        OS --> IR["Inventory Router (Lambda)"]
        IR -->|"Active Route"| IA["Inventory A (Primary Lambda)"]
        IR -.->|"Failover Route"| IB["Inventory B (Warm Standby Lambda)"]
        IA --> DDB_W["Workload DynamoDB Tables"]
        IB --> DDB_W
        OS --> DDB_W
        OS --> SQS["Amazon SQS (Payment Queue)"]
        SQS --> PS["Payment Service (Lambda)"]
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
        RW -->|"Health Checks"| IB
        RW -->|"Conditional Routing & State Writes"| DDB_C["Control-Plane DynamoDB Tables"]
        DDB_C -.->|"Per-Request Routing Read"| IR
        DASH["Dashboard (Next.js + React Flow on AWS Amplify)"] --> APIGW_C["Amazon API Gateway"]
        APIGW_C --> FAPI["FastAPI Recovery API (Python + Mangum)"]
        FAPI -->|"Read State / Graph / Metrics"| DDB_C
        FAPI -->|"Shared Graph / Policy Modules"| LIB
    end
```

### 3.2 Workload Plane Components

| Component | Status | Responsibility |
|---|---|---|
| **Amazon API Gateway** | Confirmed Baseline | Public HTTP ingress for checkout and workload health checks. |
| **Order Service (Lambda)** | Confirmed Baseline | Validates checkout requests, enforces checkout idempotency, calls `Inventory Router` to reserve stock, persists orders in DynamoDB, and enqueues payment jobs to Amazon SQS. |
| **Inventory Router (Lambda)** | Proposed MVP Decision | Decouples `Order Service` from `Inventory A`/`B`. Reads `autorecover-routing-config` from DynamoDB on every routing decision, checks circuit-breaker state, and forwards reservation/release requests to the active inventory service. |
| **Inventory A (Primary Lambda)** | Confirmed Baseline | Primary inventory service handling normal traffic with constrained concurrency to make flash-sale overload reproducible. |
| **Inventory B (Warm Standby Lambda)** | Confirmed Baseline | Deployed warm-standby inventory service sharing authoritative stock in DynamoDB. *(Deployed without Lambda Provisioned Concurrency to avoid cost.)* |
| **Workload DynamoDB Tables** | Proposed MVP Decision | Authoritative persistence for stock (`autorecover-inventory`), reservations (`autorecover-reservations`), and orders (`autorecover-orders`). |
| **Amazon SQS** | Confirmed Baseline | Decouples synchronous checkout acceptance from asynchronous payment processing. |
| **Payment Service (Lambda)** | Confirmed Baseline | Consumes payment jobs from SQS and updates order payment status asynchronously. |

### 3.3 Control Plane Components

| Component | Status | Responsibility |
|---|---|---|
| **Amazon CloudWatch** | Confirmed Baseline | Aggregates metrics (concurrent executions, throttles, errors, latency), logs, and evaluates alarms. |
| **Amazon EventBridge** | Confirmed Baseline | Routes CloudWatch Alarm State Change events to the `Recovery Worker` Lambda. |
| **Recovery Worker (Lambda + Boto3)** | Proposed MVP Decision | **Owns the automated recovery loop.** Normalizes incoming EventBridge events, creates/updates incidents, invokes NetworkX Dependency Analysis and the Recovery Policy Engine as shared Python modules, runs target health checks, updates DynamoDB routing/circuit-breaker config, executes verification checks, and writes append-only audit logs. |
| **Dependency Analysis (NetworkX)** | Confirmed Baseline | Shared Python module modeling the directed service dependency graph and computing downstream/upstream blast radius. |
| **Recovery Policy Engine** | Confirmed Baseline | Shared Python module matching normalized failure conditions and blast radius against deterministic policies and guardrails. |
| **Incident Manager** | Confirmed Baseline | Manages incident lifecycle transitions and persistence in `autorecover-incidents`. |
| **FastAPI Recovery API (Python + Mangum)** | Proposed MVP Decision | **Dashboard-facing and operator HTTP API** behind API Gateway. Exposes read views (services, dependency graph, incidents, routing config, evaluation metrics) and optional operator-triggered recovery requests; does not act as an intermediate RPC hop for automated EventBridge recovery. |
| **Control-Plane DynamoDB Tables** | Proposed MVP Decision | Persists routing configuration, incidents, policies, append-only audit logs, and evaluation run metrics. |
| **Dashboard (Next.js + React Flow)** | Confirmed Baseline | Deployed on AWS Amplify; visualizes service topology, health, blast radius, incident timeline, active routing, and comparative Baseline vs. AutoRecover metrics. |

---

## 4. Core Communication Flows

### 4.1 Synchronous Checkout, Compensation, and Async Payment Flow

1. Client sends `POST /api/v1/checkout` with `customer_id`, `items`, and `idempotency_key` to API Gateway → **Order Service**.
2. **Order Service** computes a canonical SHA-256 request fingerprint (`request_hash`) and checks `autorecover-orders` (`gsi-idempotency`) for `(customer_id, idempotency_key)`:
   - Matching key + matching `request_hash` → return the existing order (`202 Accepted` idempotent replay).
   - Matching key + different `request_hash` → return `409 Conflict` (`IDEMPOTENCY_CONFLICT`).
3. **Order Service** calls **Inventory Router** (`reserve`) with `order_id`, `items`, and derived reservation `idempotency_key`.
4. **Inventory Router** reads `autorecover-routing-config` from DynamoDB on the request path:
   - If `circuit_breaker_state == "OPEN"` for the active target and no healthy failover target is active, it immediately returns `503 SERVICE_UNAVAILABLE`.
   - Otherwise, it forwards the reservation request to `active_inventory` (`inventory-a` or `inventory-b`).
5. The active inventory service executes a concurrency-safe conditional stock deduction in `autorecover-inventory` and records the reservation in `autorecover-reservations`.
6. **Order Service** persists the order (`status: "PENDING_PAYMENT"`) in `autorecover-orders`, then sends a `SQSPaymentJob` message to **Amazon SQS**.
7. **Compensation Contract (Non-Atomic Safeguard):** DynamoDB writes and SQS sends do not share a single distributed transaction. If order persistence or SQS enqueue fails after inventory reservation succeeds, **Order Service** calls **Inventory Router** (`release`) with `reservation_id` to restore reserved stock, and returns `503` or `500` using the unified error envelope.
8. **Payment Service** consumes `SQSPaymentJob` asynchronously from SQS and updates payment status without blocking synchronous checkout.

### 4.2 Autonomous Detection, Diagnosis, Recovery, and Verification Flow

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
    EB->>RW: Invoke Recovery Worker with event
    RW->>RW: Normalise to NormalisedIncidentEvent & deduplicate
    RW->>MOD: Create incident (DETECTED -> DIAGNOSING) & compute NetworkX blast radius
    MOD->>DDB: Persist incident record
    RW->>MOD: Evaluate Recovery Policy & guardrails (retry limit, cooldown)
    MOD-->>RW: Selected action (OPEN_CIRCUIT_BREAKER + INVENTORY_FAILOVER)
    RW->>IB: GET /health (Pre-failover health check)
    IB-->>RW: 200 OK (healthy)
    RW->>DDB: Conditional update autorecover-routing-config (version + 1, active -> inventory-b)
    RW->>DDB: Append audit record & set incident -> VERIFYING
    IR->>DDB: Read updated routing config on next request
    IR->>IB: Route checkout inventory requests to Inventory B
    RW->>WL: Send verification requests via normal checkout/health path
    WL-->>RW: Verification criteria pass
    RW->>DDB: Mark incident RECOVERED & append audit record
```

### 4.3 Unhealthy Active Target Behaviour (Router + Recovery Worker)

- **During active failure before failover completes:** `Inventory A` times out or returns errors; `Inventory Router` propagates `503 SERVICE_UNAVAILABLE` (or `Inventory A` failure triggers CloudWatch alarms).
- **When `circuit_breaker_state == "OPEN"`:** `Inventory Router` short-circuits calls away from the broken primary without waiting for downstream timeouts.
- **When `Recovery Worker` executes failover:** It checks `Inventory B`'s `/health` endpoint first, atomically updates `active_inventory = "inventory-b"` and resets `circuit_breaker_state = "CLOSED"` for the new active target using DynamoDB optimistic locking (`expected version`), and records an audit entry.
- **If `Inventory B` fails health check, retry limit is exhausted, or no policy applies:** `Recovery Worker` does **not** switch traffic; it transitions the incident to `RECOVERY_FAILED` or `MANUAL_INTERVENTION_REQUIRED` and logs the audit record.

---

## 5. Data & Component Ownership Boundaries

| Data / Responsibility | Owner | Storage / Mechanism | Notes |
|---|---|---|---|
| **Inventory stock & reservations** | Workload (`Inventory A/B`) | `autorecover-inventory`, `autorecover-reservations` | Shared between `Inventory A` and `Inventory B` to prevent split-brain stock state. |
| **Orders & checkout idempotency** | Workload (`Order Service`) | `autorecover-orders` | Includes `gsi-idempotency` on `customer_id#idempotency_key`. |
| **Routing config & circuit breaker** | Control Plane writes (`Recovery Worker`); Workload reads (`Inventory Router`) | `autorecover-routing-config` | Dashboard never writes directly; `Inventory Router` only reads. |
| **Incidents, policies, audit logs, metrics** | Control Plane (`Recovery Worker` & `FastAPI`) | `autorecover-incidents`, `autorecover-policies`, `autorecover-audit-logs`, `autorecover-evaluation-runs` | `autorecover-audit-logs` is append-only. |
| **Frontend Dashboard** | `frontend/` | Consumes FastAPI `/api/v1/*` | Must never mutate DynamoDB or call AWS SDK directly. |

---

## 6. Reliability & Safety Guardrails

1. **Pre-Failover Health Checks:** `Recovery Worker` must verify `Inventory B` (`GET /health` → `200`, `status: "healthy"`) before updating routing configuration.
2. **Optimistic Concurrency Control:** Routing updates require DynamoDB conditional writes (`ConditionExpression: "version = :expected_version"`). Concurrent updates fail safely with a conflict rather than silently overwriting newer state.
3. **Retry Limits & Cooldowns:** `RecoveryPolicy` bounds `max_retries` per incident and enforces `cooldown_seconds` (`cooldown_until`) to prevent infinite loops and route flapping.
4. **Idempotent Execution:** Every `RecoveryAction` carries an `idempotency_key` (e.g., `inc-001-inventory-failover`); EventBridge at-least-once retries deduplicate via `event_id` and `idempotency_key`.
5. **Verification Gate:** `ExecutionResult.status == "SUCCEEDED"` moves the incident to `VERIFYING`, never directly to `RECOVERED`. Only passing application-level verification marks the incident `RECOVERED`.
6. **Safe Escalation:** Exhausted retries, failed standby health checks, or unmatched failure types transition the incident to `RECOVERY_FAILED` or `MANUAL_INTERVENTION_REQUIRED`.

---

## 7. Relationship to Existing `documentation/` Files

High-level narrative flow docs exist on the `architecture` branch under `documentation/`. Once Issue #2 contracts are agreed upon, `docs/architecture.md`, `docs/schemas.md`, and `docs/api-contracts.md` serve as the **authoritative interface specification** on `main` for all four contributors.

---

## 8. Open Decisions for 4-Contributor Sign-Off

1. **Inventory Router Transport:** Confirm whether `Inventory Router` runs as a dedicated Lambda behind internal API Gateway HTTP (`/internal/v1/inventory/...`, proposed here for full observability in CloudWatch and NetworkX) vs. direct Lambda-to-Lambda `boto3` invocation vs. an imported Python module inside `Order Service`.
2. **DynamoDB Table Layout:** Confirm separate per-entity tables (proposed here for clean ownership/IAM) vs. a single-table design.
3. **Terminal Failure States:** Confirm `RECOVERY_FAILED` and `MANUAL_INTERVENTION_REQUIRED` (adopted here per maintainer review) vs. `FAILED` and `ESCALATED`.
4. **Flash-Sale Load Trigger:** Confirm running the synthetic traffic burst via a local `asyncio` + `httpx` script (per maintainer PR #4 feedback) vs. adding a `POST /api/v1/simulations/flash-sale` dashboard trigger endpoint.
5. **MVP API Authentication:** Confirm whether `/api/v1/*` and `/internal/v1/*` use API keys / IAM / open hackathon CORS during the demo.
