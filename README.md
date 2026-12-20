# 🛡️ AutoRecover

[![AWS Built](https://img.shields.io/badge/Powered_by-AWS-FF9900?style=for-the-badge&logo=amazonaws&logoColor=white)](#)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg?style=for-the-badge)](#)
[![Hackathon](https://img.shields.io/badge/Bharat_Builds-Winter_Hacks_2026-6b21a8?style=for-the-badge)](#)
[![Status](https://img.shields.io/badge/Status-In_Development-orange?style=for-the-badge)](#)

### Autonomous Recovery Control Plane for Distributed Applications

> **Detect. Diagnose. Recover. Verify.**

**AutoRecover** is an autonomous infrastructure recovery system that monitors distributed applications, detects service failures and performance anomalies, analyses their impact on dependent services, and executes recovery strategies automatically.

Instead of simply alerting developers when a service goes down, AutoRecover attempts to restore application functionality and verifies whether recovery was successful.

Our signature demonstration is a flash-sale checkout system in which an overloaded inventory service threatens the entire checkout pipeline. AutoRecover detects the incident, identifies the affected services, activates a standby inventory instance, and restores checkout traffic.

---

## 🛑 The Problem

Modern applications consist of multiple interconnected services. A failure in one service can propagate through the dependency chain and affect the entire application.

Consider an e-commerce application during a major sale:
* A sudden traffic surge overwhelms the inventory service.
* Inventory requests begin timing out.
* The order service cannot complete checkout operations.
* Orders are dropped even though payment processing and other services may still be operational.

Traditional monitoring systems can detect these failures and generate alerts. However, understanding the blast radius, selecting a recovery strategy, executing it, and verifying the outcome often require manual intervention or isolated infrastructure-level automation.

**AutoRecover aims to close this gap through dependency-aware, policy-driven recovery orchestration.**

---

## 💡 Our Solution

AutoRecover introduces an autonomous recovery control plane that continuously observes an application's health and dependency relationships. 

Its core workflow is:
1. **Detect:** Identify service failures and abnormal behaviour using application metrics and infrastructure events.
2. **Diagnose:** Analyse service dependencies and calculate the blast radius of an incident.
3. **Decide:** Select an appropriate recovery policy based on failure type, severity, and dependency impact.
4. **Recover:** Execute the selected action using AWS services and application-level routing controls.
5. **Verify:** Check whether the recovery actually restored application health.
6. **Report:** Record the incident, recovery actions, timeline, and measurable outcomes.

*The goal is not merely to restart failed services. It is to restore application functionality while minimising disruption to dependent services.*

---

## 🏗️ System Architecture

AutoRecover consists of two major parts:
* **Workload Plane:** The distributed application being monitored.
* **Control Plane:** AutoRecover's monitoring, analysis, decision-making, and recovery infrastructure.

### 1. Workload Plane — E-Commerce Checkout System
We use a simplified e-commerce checkout application as our demonstration environment.

```text
                    USERS
                      |
                      v
              API GATEWAY
                      |
                      v
                ORDER SERVICE
                      |
                      v
              INVENTORY ROUTER
                 /        \
                /          \
               v            v
        INVENTORY A      INVENTORY B
          PRIMARY        WARM STANDBY
                \          /
                 \        /
                  v      v
               DYNAMODB
          (Shared inventory state)


                ORDER SERVICE
                      |
                      v
                 AMAZON SQS
                      |
                      v
               PAYMENT SERVICE
```

| Component | Responsibility |
|---|---|
| **API Gateway** | Entry point for incoming checkout requests |
| **Order Service** | Coordinates checkout and order creation |
| **Inventory Router** | Directs inventory requests to the active inventory instance |
| **Inventory A** | Primary inventory service handling normal traffic |
| **Inventory B** | Warm standby inventory service available for failover |
| **DynamoDB** | Stores authoritative inventory and order data |
| **Amazon SQS** | Holds pending payment-processing jobs |
| **Payment Service** | Processes queued payment jobs asynchronously |

**Inventory failover:** Inventory A and B share the same authoritative inventory state stored in DynamoDB. Under normal conditions, Inventory A handles requests while B remains ready as a warm standby. When AutoRecover detects that Inventory A is unhealthy, the Recovery Worker updates the active inventory routing configuration in DynamoDB. The Inventory Router reads this configuration and directs new requests to Inventory B without requiring an application restart.

### 2. Control Plane — AutoRecover
The control plane operates independently of the workload services.

```text
                   AUTORECOVER DASHBOARD
                    Next.js + React Flow
                            |
                            v
                       API GATEWAY
                            |
                            v
                   FASTAPI RECOVERY API
                            |
               +------------+------------+
               |            |            |
               v            v            v
          INCIDENT      DEPENDENCY    RECOVERY
          MANAGER        ANALYSIS      POLICIES
                            |
                         NetworkX
               |            |            |
               +------------+------------+
                            |
                            v
                      DYNAMODB
                Incidents, Policies,
                Routing Config, Audit Logs


       WORKLOAD METRICS AND EVENTS
                    |
                    v
                CLOUDWATCH
             Metrics, Logs, Alarms
                    |
                    v
                EVENTBRIDGE
             Alarm State Changes
                    |
                    v
             RECOVERY WORKER
                AWS Lambda
                    |
             +------+------+
             |             |
             v             v
       HEALTH CHECKS   RECOVERY ACTIONS
             |             |
             |             v
             |       DYNAMODB ROUTING
             |        CONFIGURATION
             |             |
             +-------------+
                           |
                           v
                    INVENTORY ROUTER
```

| Component | Responsibility |
|---|---|
| **Dashboard** | Visualises topology, service health, incidents, and recovery activity |
| **FastAPI Backend** | Exposes control-plane APIs and coordinates recovery logic |
| **NetworkX** | Models service dependencies and calculates blast radius |
| **Recovery Engine** | Selects appropriate recovery actions |
| **Recovery Worker** | Executes AWS and application-level recovery operations |
| **DynamoDB** | Stores incidents, policies, routing configuration, and audit records |
| **EventBridge** | Connects infrastructure events to the recovery pipeline |
| **CloudWatch** | Provides infrastructure metrics, logs, and alarms |

---

## 🛠️ Technology Stack

The project uses a **serverless-first AWS architecture** to minimise deployment complexity and make rapid recovery demonstrations practical within the hackathon timeline.

| Layer | Technology | Purpose |
|---|---|---|
| **Frontend** | Next.js + React Flow | Dashboard interface & interactive topology |
| **Hosting** | AWS Amplify | Frontend deployment |
| **Recovery API** | Python + FastAPI + Mangum | Serverless control-plane APIs |
| **Algorithms** | NetworkX | Dependency analysis and blast-radius calculation |
| **Workload Services** | AWS Lambda | Order, Inventory A/B, and Payment services |
| **Entry Point** | Amazon API Gateway | HTTP routing and request entry |
| **Events** | Amazon EventBridge | Event-driven detection and orchestration |
| **Recovery Execution**| AWS Lambda + Boto3 | Routing configuration updates via AWS SDK |
| **Database** | Amazon DynamoDB | Application and control-plane persistence |
| **Async Queue** | Amazon SQS | Decoupled payment processing |
| **Monitoring** | Amazon CloudWatch | Metrics, logs, alarms, and observability |
| **IaC** | AWS SAM | Reproducible serverless deployment |

> **Why a serverless architecture?**
> AWS Lambda avoids the need to maintain container clusters for a short-duration hackathon. Lambda does not expose conventional per-instance CPU utilisation, so overload detection relies on concurrent executions, throttles, and application-level latency. We simulate constrained capacity to make the failure scenario perfectly reproducible.

---


# Signature Demonstration: Flash-Sale Failure and Automatic Recovery

Our primary demonstration reproduces a traffic surge during an e-commerce sale.

## Stage 1 — Normal Operation

- Checkout requests enter through API Gateway.
- Order Service coordinates the checkout.
- Inventory Router directs requests to Inventory A.
- Inventory B remains on standby.
- Orders are stored in DynamoDB.
- Payment processing is handled asynchronously through SQS.

All services are healthy.

## Stage 2 — Failure Injection

The user clicks **Simulate Flash Sale** on the AutoRecover dashboard.

A synthetic traffic generator sends a sudden burst of checkout requests.

Inventory A begins experiencing:

- Increasing request latency.
- Higher concurrent executions.
- Request failures and throttling.
- An increasing number of checkout timeouts.

The dashboard marks Inventory A as unhealthy.

## Stage 3 — Blast-Radius Analysis

AutoRecover identifies Inventory A as the source of the incident.

Using NetworkX, it analyses the service dependency graph.

The dashboard highlights:

- Inventory A as the failed component.
- Order Service as an affected dependent.
- The resulting checkout failures.
- The current impact on application availability.

An incident is created and recorded.

## Stage 4 — Autonomous Recovery

The recovery policy engine selects the inventory failover policy.

The recovery worker:

1. Opens the circuit breaker for Inventory A.
2. Checks the health of Inventory B.
3. Updates the active inventory routing configuration.
4. Directs new inventory requests to Inventory B.
5. Records the recovery action and execution result.

The dashboard displays the decision and updates the dependency graph to show the new active route.

## Stage 5 — Recovery Verification

AutoRecover sends verification requests through the normal checkout path.

It checks:

- Inventory B health.
- Successful inventory lookups.
- Checkout success rate.
- Request latency.
- Error rate.

Once the verification criteria are met, the incident is marked as recovered.

The dashboard presents the incident timeline and recovery metrics.


---


# Recovery Policies

The initial implementation will support the following policies.

| Failure Condition | Recovery Action | Verification |
|---|---|---|
| Inventory latency spike | Open circuit breaker and switch to Inventory B | Successful inventory requests |
| Inventory A unavailable | Fail over to healthy Inventory B | Checkout requests succeed |
| Payment processing backlog | Continue accepting valid orders and queue payment jobs | Queue processing resumes |
| High checkout traffic | Apply controlled traffic and capacity management | Latency and success rate improve |

## Recovery Guardrails

Recovery policies will include the following safeguards:

- **Health Checks:** Verify the health of target services before initiating recovery.
- **Retry Limits:** Restrict the number of recovery attempts to prevent retry loops.
- **Cooldown Periods:** Prevent repeated recovery actions within a short time window.
- **Idempotent Execution:** Ensure repeated execution of a recovery action does not produce unintended side effects.
---



## Metrics and Evaluation

AutoRecover will measure actual performance rather than display predetermined improvement figures.

## Dashboard Metrics

| Metric | Description |
|---|---|
| Mean Time to Detect (MTTD) | Time between failure onset and incident detection |
| Mean Time to Recover (MTTR) | Time between failure onset and verified recovery |
| Checkout Success Rate | Percentage of successful checkout requests |
| Failed Orders | Number of failed checkout attempts |
| Request Latency | p50 and p95 latency |
| Service Availability | Percentage of successful health checks |
| Recovery Success Rate | Percentage of recovery actions that pass verification |
| Blast Radius | Number of dependent services affected |

## Comparative Evaluation

We will compare two controlled runs:

### 1. Baseline

Flash-sale traffic with automatic recovery disabled.

### 2. AutoRecover

The same traffic scenario with automatic recovery enabled.

This comparison allows us to demonstrate the actual reduction in failed requests and recovery time using measured results rather than assumed improvements.


---

## Deployment

See [docs/deployment.md](docs/deployment.md) for the complete AWS SAM backend deployment workflow, parameter reference, DynamoDB seeding instructions, AWS Amplify frontend setup, and cleanup guide.


