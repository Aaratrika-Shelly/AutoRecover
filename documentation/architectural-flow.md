# AutoRecover — Architectural Flow

> **Reference:** Based on the system design specified in [README.md](../README.md).

AutoRecover separates the monitored distributed application from the autonomous recovery infrastructure using a **dual-plane serverless AWS architecture**:

1. **Workload Plane** — The distributed e-commerce checkout application handling user traffic.
2. **Control Plane** — The autonomous monitoring, dependency/blast-radius analysis, policy decision, recovery execution, and verification system.

---

## 1. High-Level Dual-Plane Architecture

```mermaid
flowchart TB
    subgraph WP["Workload Plane (E-Commerce Checkout)"]
        U["Users / Traffic Generator"] --> APIGW_W["Amazon API Gateway"]
        APIGW_W --> OS["Order Service (AWS Lambda)"]
        OS --> IR["Inventory Router"]
        IR -->|"Active Route"| IA["Inventory A (Primary Lambda)"]
        IR -.->|"Failover Route"| IB["Inventory B (Warm Standby Lambda)"]
        IA --> DDB_W["Amazon DynamoDB (Shared Inventory & Orders)"]
        IB --> DDB_W
        OS --> SQS["Amazon SQS (Payment Queue)"]
        SQS --> PS["Payment Service (AWS Lambda)"]
    end

    subgraph OBS["Observability & Event Bus"]
        IA -.->|"Metrics, Logs, Throttles"| CW["Amazon CloudWatch"]
        OS -.->|"Metrics, Logs, Timeouts"| CW
        PS -.->|"Queue / Processing Metrics"| CW
        CW -->|"Alarm State Changes"| EB["Amazon EventBridge"]
    end

    subgraph CP["Control Plane (AutoRecover)"]
        EB -->|"Trigger"| RW["Recovery Worker (AWS Lambda + Boto3)"]
        DASH["AutoRecover Dashboard (Next.js + React Flow on AWS Amplify)"] --> APIGW_C["Amazon API Gateway"]
        APIGW_C --> FAPI["FastAPI Recovery API (Python + Mangum)"]
        FAPI --> IM["Incident Manager"]
        FAPI --> DA["Dependency Analysis (NetworkX)"]
        FAPI --> RP["Recovery Policies Engine"]
        IM --> DDB_C["Amazon DynamoDB (Incidents, Policies, Routing Config, Audit Logs)"]
        DA --> DDB_C
        RP --> DDB_C
        RW -->|"Health Checks"| IB
        RW -->|"Update Active Route / Circuit Breaker"| DDB_C
        RW -->|"Audit & Status"| FAPI
        DDB_C -.->|"Read Active Routing Config"| IR
    end
```

---

## 2. Workload Plane Flow

The Workload Plane models a decoupled serverless e-commerce checkout pipeline designed so that routing changes take effect dynamically without application restarts.

### 2.1 Synchronous Checkout & Inventory Flow

1. **Ingress (`API Gateway`):** Incoming HTTP checkout requests enter through Amazon API Gateway.
2. **Orchestration (`Order Service`):** The Order Service Lambda coordinates checkout validation and order creation.
3. **Dynamic Routing (`Inventory Router`):** Rather than hardcoding a single inventory endpoint, the Order Service calls the Inventory Router, which reads the active routing configuration stored in DynamoDB.
4. **Active / Standby Execution (`Inventory A` & `Inventory B`):**
   - **Normal state:** Requests route to **Inventory A (Primary)**. **Inventory B (Warm Standby)** remains provisioned and ready.
   - **Shared state (`DynamoDB`):** Both Inventory A and Inventory B read/write against the same authoritative DynamoDB inventory state, preventing split-brain inventory data during failover.

### 2.2 Asynchronous Payment Flow

5. **Decoupled Queuing (`Amazon SQS`):** Once order validation succeeds, the Order Service enqueues a pending payment-processing job onto Amazon SQS.
6. **Asynchronous Fulfillment (`Payment Service`):** The Payment Service Lambda consumes messages from SQS and processes payments independently of synchronous checkout latency. Because payments are queued, temporary payment backlogs do not force the Order Service to drop valid orders.

---

## 3. Control Plane Closed-Loop Flow

AutoRecover implements a continuous six-phase control loop: **Detect → Diagnose → Decide → Recover → Verify → Report**.

```mermaid
sequenceDiagram
    autonumber
    participant WL as Workload Services (Inventory A / Order)
    participant CW as Amazon CloudWatch
    participant EB as Amazon EventBridge
    participant RW as Recovery Worker (Lambda)
    participant API as FastAPI + NetworkX + Policy Engine
    participant DDB as DynamoDB (Control & Routing Config)
    participant IB as Inventory B (Warm Standby)
    participant IR as Inventory Router
    participant UI as Dashboard (Next.js + React Flow)

    WL->>CW: Emit latency, concurrent executions, throttles, errors
    CW->>EB: Publish Alarm State Change
    EB->>RW: Invoke Recovery Worker
    RW->>API: Report failure event & fetch diagnosis
    API->>API: Run NetworkX blast-radius analysis
    API->>DDB: Create Incident record
    API->>API: Evaluate Recovery Policies & Guardrails
    API-->>RW: Return selected policy (e.g., Inventory Failover)

    RW->>RW: Open circuit breaker for Inventory A
    RW->>IB: Run pre-failover health check
    IB-->>RW: Healthy
    RW->>DDB: Update active inventory routing config -> Inventory B
    IR->>DDB: Read updated routing configuration
    IR->>IB: Direct new inventory requests to Inventory B

    RW->>WL: Send verification requests via normal checkout path
    WL-->>RW: Confirm health, latency, and error-rate thresholds
    RW->>DDB: Mark incident recovered & write audit log
    UI->>API: Poll / fetch topology, incident timeline, and metrics
```

### 3.1 Phase-by-Phase Breakdown

| Phase | Control Plane Components | Flow & Responsibilities |
|---|---|---|
| **1. Detect** | CloudWatch, EventBridge | Workload services emit metrics and logs (concurrent executions, throttles, request failures, application-level latency). CloudWatch alarms detect anomalies and emit alarm state-change events to EventBridge. |
| **2. Diagnose** | FastAPI Recovery API, Incident Manager, NetworkX | The Incident Manager creates an incident record. Dependency Analysis builds and traverses a **NetworkX** service dependency graph to pinpoint the root component and compute the **blast radius** (affected upstream/downstream services such as `Order Service` and checkout availability). |
| **3. Decide** | Recovery Policies Engine, DynamoDB | Matches failure condition, severity, and blast radius against stored policies (e.g., latency spike, service unavailable, payment backlog, high checkout traffic) while enforcing guardrails. |
| **4. Recover** | Recovery Worker (Lambda + Boto3), DynamoDB, Inventory Router | Performs target health checks, opens circuit breakers on degraded targets, and updates the active routing configuration in DynamoDB. The Inventory Router picks up the routing update dynamically with zero app restarts. |
| **5. Verify** | Recovery Worker, Workload Path | Sends synthetic/normal checkout verification requests through the standard checkout path, checking standby health, successful inventory lookups, checkout success rate, latency, and error rate before closing the incident. |
| **6. Report** | Incident Manager, DynamoDB, Next.js + React Flow Dashboard | Persists the incident timeline, executed recovery actions, audit logs, and measured metrics (MTTD, MTTR, p50/p95 latency, blast radius) and visualizes live topology state in the dashboard. |

---

## 4. Recovery Guardrails Flow

Before and during recovery execution, the Control Plane enforces four safety guardrails to prevent cascading failures or oscillation:

```mermaid
flowchart LR
    T["Policy Triggered"] --> HC{"Target Health Check Passed?"}
    HC -- "No" --> ABORT["Abort Failover & Escalate / Log"]
    HC -- "Yes" --> RL{"Within Retry Limit?"}
    RL -- "No" --> STOP["Halt Retries (Prevent Retry Loop)"]
    RL -- "Yes" --> CD{"Cooldown Period Elapsed?"}
    CD -- "No" --> SKIP["Skip Action (Prevent Flapping)"]
    CD -- "Yes" --> IDEM["Execute Idempotent Recovery Action"]
    IDEM --> VER["Run Post-Recovery Verification"]
```

- **Health Checks:** Validates that the target failover service (e.g., Inventory B) is healthy before shifting traffic.
- **Retry Limits:** Caps automated remediation attempts to avoid infinite retry loops.
- **Cooldown Periods:** Enforces a waiting window between consecutive recovery actions to prevent rapid route flapping.
- **Idempotent Execution:** Guarantees that repeated invocations of a recovery step (e.g., setting the active route to `Inventory B` or opening a circuit breaker) yield a consistent state without unintended side effects.

---

## 5. Technology Mapping by Architectural Layer

| Layer | Technology | Role in Architectural Flow |
|---|---|---|
| **Frontend** | Next.js + React Flow (AWS Amplify) | Interactive dependency graph, live health visualization, failure injection trigger, and metrics dashboard |
| **Control Plane API** | Python + FastAPI + Mangum | Serverless API layer bridging the dashboard, Incident Manager, NetworkX analysis, and policy engine |
| **Graph & Blast Radius** | NetworkX | Service dependency modeling and downstream/upstream impact computation |
| **Detection & Events** | Amazon CloudWatch + Amazon EventBridge | Telemetry aggregation, alarm evaluation, and event-driven trigger into the recovery pipeline |
| **Execution** | AWS Lambda + Boto3 | Stateless Recovery Worker executing health checks, circuit-breaker updates, and DynamoDB routing changes |
| **Workload Services** | AWS Lambda + Amazon API Gateway | Serverless checkout pipeline (`Order Service`, `Inventory A`, `Inventory B`, `Payment Service`) |
| **State & Audit Persistence** | Amazon DynamoDB | Shared authoritative inventory/order data plus control-plane incidents, policies, routing config, and audit logs |
| **Async Buffering** | Amazon SQS | Decouples checkout acceptance from asynchronous payment processing |
| **Deployment (IaC)** | AWS SAM | Reproducible serverless deployment of workload and control-plane resources |
