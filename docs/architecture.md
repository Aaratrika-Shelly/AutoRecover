# AutoRecover Architecture

**Status:** Initial draft for team review\
**Version:** 0.1\
**Scope:** MVP architecture and component boundaries

## 1. Purpose

AutoRecover is a dependency-aware recovery control plane for a
distributed application. It observes workload health, detects incidents,
analyses affected services, selects a recovery policy, executes a
recovery action, and verifies whether application functionality has
returned.

The initial demonstration is an e-commerce checkout workload in which an
unhealthy primary inventory service can be replaced by a healthy
standby.

This document defines the intended component boundaries and
communication paths. It does not prescribe every internal implementation
detail.

## 2. Architectural principles

1.  **Separate workload from control plane.** The workload performs
    checkout operations. The control plane observes and manages the
    workload.
2.  **Contracts before implementation.** Components communicate through
    documented HTTP APIs, events, and data schemas.
3.  **Recovery must be verified.** A successful infrastructure/API
    operation alone does not prove that checkout has recovered.
4.  **Prefer safe, bounded automation.** Recovery actions must be
    health-checked, retry-limited, auditable, and safe to repeat where
    possible.
5.  **Keep the MVP deterministic.** Initial recovery decisions should
    use explicit policies and rules, not an opaque ML model.

## 3. System context

### 3.1 Workload plane

The workload plane is the e-commerce application being monitored.

  -----------------------------------------------------------------------
  Component                           Responsibility
  ----------------------------------- -----------------------------------
  API Gateway                         Public entry point for checkout
                                      requests

  Order Service                       Validates checkout requests,
                                      coordinates inventory reservation,
                                      creates order records

  Inventory Router                    Selects the currently active
                                      inventory service

  Inventory A                         Primary inventory service

  Inventory B                         Warm standby inventory service

  DynamoDB                            Authoritative inventory/order data
                                      and inventory routing
                                      configuration, as applicable

  Amazon SQS                          Buffers asynchronous
                                      payment-processing jobs

  Payment Service                     Processes payment jobs from the
                                      queue
  -----------------------------------------------------------------------

The Order Service communicates with the Inventory Router through an
agreed service interface. It must not need to know whether Inventory A
or Inventory B is active.

### 3.2 Control plane

  -----------------------------------------------------------------------
  Component                           Responsibility
  ----------------------------------- -----------------------------------
  Dashboard                           Displays service topology, health,
                                      incidents, and recovery activity

  FastAPI Recovery API                Provides control-plane HTTP
                                      endpoints for dashboard and
                                      operator interactions

  Incident Manager                    Creates, updates, and retrieves
                                      incident records

  Dependency Analysis                 Uses the dependency graph to
                                      calculate affected services / blast
                                      radius

  Recovery Policy Engine              Selects an allowed recovery action
                                      based on incident and policy
                                      conditions

  Recovery Worker                     Executes recovery actions and
                                      verification checks

  NetworkX                            Provides graph representation and
                                      graph-analysis operations

  DynamoDB                            Persists incidents, policies,
                                      routing configuration, and audit
                                      records

  CloudWatch                          Collects workload metrics/logs and
                                      evaluates alarms

  EventBridge                         Routes alarm state-change events to
                                      the recovery workflow

  AWS Lambda                          Runs serverless workload and
                                      recovery functions
  -----------------------------------------------------------------------

## 4. Main communication flows

### 4.1 Checkout flow

1.  A client sends a checkout request through API Gateway.
2.  API Gateway invokes/routes to the Order Service.
3.  The Order Service validates the request.
4.  The Order Service asks the Inventory Router to reserve the requested
    items.
5.  The Inventory Router reads the active-inventory configuration and
    forwards the request to the active inventory service.
6.  The inventory service performs a concurrency-safe reservation
    against authoritative inventory data.
7.  The Order Service persists the order.
8.  The Order Service places a payment job on SQS.
9.  The Payment Service processes the queued job asynchronously.

**Important contract:** The exact ordering and compensation behaviour
for inventory reservation, order persistence, and payment enqueueing
must be agreed by the workload owners. A DynamoDB write and an SQS send
are not one atomic transaction.

### 4.2 Detection and recovery flow

1.  Workload metrics and logs are emitted to CloudWatch.
2.  A CloudWatch alarm changes state when a configured failure condition
    is met.
3.  EventBridge receives the alarm state-change event and routes it to
    the Recovery Worker.
4.  The Recovery Worker normalises the incoming event into the internal
    incident/event schema.
5.  The Incident Manager records or updates the incident.
6.  Dependency Analysis calculates the affected services using the
    agreed graph schema.
7.  The Recovery Policy Engine selects an allowed action.
8.  The Recovery Worker checks the target service's health before
    acting.
9.  For inventory failover, the worker updates the active-inventory
    routing configuration.
10. The Inventory Router uses the updated configuration for subsequent
    requests.
11. The Recovery Worker sends verification requests through the normal
    application path and evaluates the agreed success criteria.
12. The incident and audit records are updated with the outcome.

### 4.3 Dashboard flow

1.  The frontend requests service, graph, incident, and recovery
    information from the FastAPI Recovery API.
2.  The API returns data using the response schemas in `schemas.md` and
    `api-contracts.md`.
3.  The dashboard renders the topology and incident/recovery timeline.
4.  Any operator-triggered action must use an explicitly documented API
    endpoint and be recorded in the audit log.

## 5. Component boundaries

-   **Workload services** own application behaviour and application
    data.
-   **Inventory Router** owns request routing behaviour, but the routing
    configuration is shared state with a documented schema.
-   **Control plane** owns incident analysis, policy selection, recovery
    orchestration, and audit history.
-   **Recovery Worker** is the component that performs AWS/application
    recovery operations. The dashboard must not directly modify workload
    routing state.
-   **Frontend** displays information and submits documented operator
    requests. It does not independently decide recovery policy.
-   **Infrastructure** defines/deploys AWS resources and permissions. It
    should not contain business recovery decisions.

## 6. Shared contracts

The following contracts are defined in `schemas.md`:

-   Inventory routing configuration
-   Service and dependency graph
-   Incident record
-   Normalised incident event
-   Recovery action and execution result
-   Audit record

The HTTP interfaces are defined in `api-contracts.md`.

## 7. Reliability and safety requirements

The MVP should implement or explicitly document these safeguards:

-   **Target health check:** Do not fail over to a standby that is
    unhealthy.
-   **Idempotency:** Repeating the same recovery request must not create
    unintended duplicate effects.
-   **Retry limits:** Bound retries for recovery and verification
    operations.
-   **Cooldown:** Avoid repeatedly triggering the same recovery action
    during an active incident.
-   **Concurrency control:** Prevent conflicting recovery workers from
    overwriting routing state.
-   **Auditability:** Record who/what initiated an action, what changed,
    and the result.
-   **Verification:** Mark an incident recovered only after
    application-level checks pass.
-   **Failure escalation:** If no safe recovery action is available,
    preserve the incident and report that manual intervention is
    required.
