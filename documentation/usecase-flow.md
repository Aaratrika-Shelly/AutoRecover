# AutoRecover — Use-Case Flow Documentation

> **Reference:** Based on the demonstration scenarios, recovery policies, guardrails, and evaluation methodology in [README.md](../README.md).

This document details the operational use-case flows supported by AutoRecover, from its signature flash-sale failover demonstration to policy-specific remediation paths and comparative evaluation runs.

---

## 1. Primary Use Case: Flash-Sale Traffic Surge & Autonomous Inventory Failover

**Actors:** End Users / Synthetic Traffic Generator, Operator (Dashboard), Workload Plane, AutoRecover Control Plane.

**Goal:** Automatically detect an overloaded primary inventory service (`Inventory A`) during a flash sale, quantify blast radius on checkout, fail over seamlessly to a warm standby (`Inventory B`), and verify restored checkout functionality.

### End-to-End State Flow

```mermaid
stateDiagram-v2
    [*] --> NormalOperation
    NormalOperation --> FailureInjection: User clicks "Simulate Flash Sale"
    FailureInjection --> BlastRadiusAnalysis: CloudWatch alarm -> EventBridge -> Incident created
    BlastRadiusAnalysis --> AutonomousRecovery: Policy Engine selects Inventory Failover
    AutonomousRecovery --> RecoveryVerification: Circuit breaker opened & route switched to Inventory B
    RecoveryVerification --> Recovered: Health, latency, error & checkout criteria met
    RecoveryVerification --> AutonomousRecovery: Verification failed (within retry & cooldown limits)
    Recovered --> [*]
```

### Stage-by-Stage Use-Case Steps

#### Stage 1 — Normal Operation
1. Checkout requests arrive at **Amazon API Gateway** and invoke the **Order Service**.
2. The **Order Service** queries inventory through the **Inventory Router**, which reads DynamoDB and routes traffic to **Inventory A (Primary)**.
3. **Inventory B** remains idle on warm standby, sharing the same authoritative inventory state in **DynamoDB**.
4. Valid orders are persisted in DynamoDB and payment jobs are pushed asynchronously to **Amazon SQS** for the **Payment Service**.
5. Dashboard shows all services healthy and baseline metrics nominal.

#### Stage 2 — Failure Injection
1. The operator clicks **Simulate Flash Sale** on the AutoRecover dashboard.
2. A synthetic traffic generator sends a burst of concurrent checkout requests against the Workload Plane (with constrained capacity on Inventory A to keep the scenario reproducible).
3. **Inventory A** exhibits:
   - Rising request latency
   - Elevated concurrent executions
   - Request failures and throttling
   - Increasing checkout timeouts at the **Order Service**
4. **Amazon CloudWatch** detects threshold breaches, changes alarm state, and emits an event via **Amazon EventBridge**.
5. The dashboard updates **Inventory A** status to **unhealthy**.

#### Stage 3 — Blast-Radius Analysis
1. The **Recovery Worker** / **FastAPI Recovery API** receives the anomaly signal and opens an incident in **DynamoDB**.
2. **Dependency Analysis (NetworkX)** traverses the service dependency graph starting at **Inventory A**.
3. The Control Plane identifies:
   - **Root Component:** Inventory A
   - **Affected Dependent:** Order Service
   - **Business Impact:** Degraded checkout availability and failing checkout requests
4. The React Flow topology on the dashboard highlights the failed node, impacted edges, and blast-radius count.

#### Stage 4 — Autonomous Recovery
1. The **Recovery Policy Engine** matches the incident to the **Inventory Failover Policy** and validates guardrails (retry count, cooldown window).
2. The **Recovery Worker** executes the remediation sequence:
   1. Opens the circuit breaker for **Inventory A** to stop sending failing traffic.
   2. Performs a pre-failover health check on **Inventory B**.
   3. Updates the active inventory routing configuration in **DynamoDB** to point to **Inventory B**.
   4. Logs the recovery decision and execution result in DynamoDB audit logs.
3. The **Inventory Router** immediately directs subsequent inventory requests to **Inventory B** without restarting any service.
4. The dashboard updates the live dependency graph to display the new active route.

#### Stage 5 — Recovery Verification
1. AutoRecover dispatches verification requests through the normal checkout path.
2. It validates five recovery criteria:
   - **Inventory B** health check status
   - Successful inventory lookups
   - Checkout success rate recovery
   - Request latency within acceptable bounds
   - Reduced error rate
3. Once all criteria pass, the incident is marked **Recovered**, and the dashboard displays the complete incident timeline and MTTD/MTTR metrics.

---

## 2. Policy-Driven Recovery Use-Case Flows

AutoRecover maps specific failure conditions to targeted policies and verification checks.

```mermaid
flowchart TD
    INC["Detected Incident + NetworkX Blast Radius"] --> COND{"Failure Condition?"}

    COND -->|"Inventory latency spike"| P1["Action: Open circuit breaker & switch route to Inventory B"]
    P1 --> V1["Verify: Successful inventory requests"]

    COND -->|"Inventory A unavailable"| P2["Action: Health-check & fail over to Inventory B"]
    P2 --> V2["Verify: End-to-end checkout requests succeed"]

    COND -->|"Payment processing backlog"| P3["Action: Keep accepting valid orders & buffer payments in SQS"]
    P3 --> V3["Verify: SQS queue processing resumes"]

    COND -->|"High checkout traffic"| P4["Action: Apply controlled traffic & capacity management"]
    P4 --> V4["Verify: Latency & checkout success rate improve"]
```

### Use Case 2A — Inventory Latency Spike
- **Trigger:** Elevated p95 latency and rising concurrent executions on `Inventory A`.
- **Precondition:** `Inventory B` passes health check; cooldown period elapsed.
- **Action:** Open circuit breaker on `Inventory A` and switch DynamoDB routing configuration to `Inventory B`.
- **Verification:** Confirm inventory lookup requests succeed with normalized latency.

### Use Case 2B — Inventory A Unavailable
- **Trigger:** Hard unavailability, timeouts, or 5xx errors from `Inventory A`.
- **Precondition:** `Inventory B` is healthy and within retry limit.
- **Action:** Fail over active inventory route in DynamoDB from `Inventory A` to `Inventory B`.
- **Verification:** Execute end-to-end checkout test requests and confirm checkout completion.

### Use Case 2C — Payment Processing Backlog
- **Trigger:** Delay or backlog growth in the `Payment Service` / `Amazon SQS` queue.
- **Blast-Radius Insight:** Because payment processing is decoupled from synchronous checkout via SQS, the `Order Service` does not need to reject valid customer orders.
- **Action:** Continue accepting valid orders and queuing payment jobs into Amazon SQS.
- **Verification:** Monitor SQS queue depth and confirm Payment Service drains backlog as processing resumes.

### Use Case 2D — High Checkout Traffic
- **Trigger:** Broad checkout surge affecting overall request throughput and latency.
- **Action:** Apply controlled traffic and capacity management policies across the checkout entry path.
- **Verification:** Confirm request latency decreases and checkout success rate stabilizes.

---

## 3. Guardrail & Exception Flows

To ensure automated recovery never worsens an outage, every policy execution follows guardrail checks:

| Exception Condition | System Behavior | Outcome |
|---|---|---|
| **Standby Target (`Inventory B`) Unhealthy** | Pre-failover health check fails before routing change. | Failover is aborted; incident remains open and logged to prevent routing traffic to a broken standby. |
| **Retry Limit Reached** | Incident exceeds maximum permitted automated recovery attempts. | Recovery Worker halts further retries to prevent infinite recovery loops. |
| **Cooldown Period Active** | Another recovery attempt was executed within the configured cooldown window. | Action is suppressed until cooldown expires, preventing rapid traffic oscillation (flapping). |
| **Duplicate Trigger / Event** | EventBridge or alarm re-fires for an already-mitigated failure. | **Idempotent execution** ensures duplicate routing updates or circuit-breaker writes produce no unintended side effects. |

---

## 4. Comparative Evaluation Use Case (Baseline vs. AutoRecover)

AutoRecover includes a controlled evaluation workflow to measure actual operational improvements rather than relying on assumed figures.

```mermaid
flowchart LR
    LOAD["Identical Flash-Sale Traffic Profile"] --> R1["Run 1: Baseline (AutoRecover Disabled)"]
    LOAD --> R2["Run 2: AutoRecover (Autonomous Recovery Enabled)"]

    R1 --> M1["Measure: Failed Orders, Checkout Success Rate, p50/p95 Latency, Availability"]
    R2 --> M2["Measure: MTTD, MTTR, Recovery Success Rate, Blast Radius, Failed Orders, p50/p95 Latency"]

    M1 --> CMP["Dashboard Comparative Analysis"]
    M2 --> CMP
```

### Evaluation Steps
1. **Run 1 — Baseline:** Execute the flash-sale traffic burst with autonomous recovery disabled; record failed orders, timeout duration, checkout success rate, and p50/p95 latency.
2. **Run 2 — AutoRecover:** Execute the exact same flash-sale traffic burst with AutoRecover enabled; record detection time, failover execution, verification completion, and post-failover checkout metrics.
3. **Compare Measured Metrics on the Dashboard:**
   - **Mean Time to Detect (MTTD):** Failure onset → incident detection
   - **Mean Time to Recover (MTTR):** Failure onset → verified recovery
   - **Checkout Success Rate:** Percentage of successful checkouts
   - **Failed Orders:** Total failed checkout attempts
   - **Request Latency:** p50 and p95 latency
   - **Service Availability:** Percentage of successful health checks
   - **Recovery Success Rate:** Percentage of recovery actions passing verification
   - **Blast Radius:** Number of dependent services affected
