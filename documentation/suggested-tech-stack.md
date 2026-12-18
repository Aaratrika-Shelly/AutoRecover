# AutoRecover — Suggested Technology Stack

> **Reference:** Expands on the baseline technology stack defined in [README.md](../README.md#L177-L198) and maps suggested libraries, tooling, and alternatives across the repository's modules (`frontend/`, `control-plane/`, `workload/`, and `infrastructure/`).
>
> Technologies explicitly chosen in `README.md` are marked **Baseline (README)**; supporting libraries, testing tools, and upgrade options are marked **Suggested**.

---

## 1. Stack Overview by Repository Module

```mermaid
flowchart TB
    subgraph FE["frontend/ (Dashboard & Visualization)"]
        FE_CORE["Next.js + React + TypeScript"]
        FE_FLOW["React Flow (Topology Graph)"]
        FE_UI["Tailwind CSS + Lucide Icons"]
        FE_HOST["AWS Amplify"]
    end

    subgraph CP["control-plane/ (Recovery Brain)"]
        CP_API["Python + FastAPI + Mangum"]
        CP_GRAPH["NetworkX (Blast-Radius Graph)"]
        CP_SDK["Boto3 + Pydantic"]
        CP_WORKER["Recovery Worker (AWS Lambda)"]
    end

    subgraph WL["workload/ (E-Commerce Demo App)"]
        WL_FN["AWS Lambda (Python)"]
        WL_GW["Amazon API Gateway"]
        WL_Q["Amazon SQS"]
        WL_DB["Amazon DynamoDB"]
    end

    subgraph INFRA["infrastructure/ (IaC, Events & Monitoring)"]
        INF_IAC["AWS SAM (template.yaml)"]
        INF_EVT["Amazon EventBridge + CloudWatch"]
        INF_LOAD["Synthetic Load Generator (k6 / Locust / Python asyncio)"]
    end

    FE --> CP
    CP --> INFRA
    INFRA --> WL
    CP --> WL_DB
```

---

## 2. Frontend Layer (`frontend/`)

| Category | Technology | Status | Purpose & Rationale |
|---|---|---|---|
| **Framework** | **Next.js (App Router)** | Baseline (README) | Provides fast React rendering, routing, and clean static/SSR deployment on AWS Amplify. |
| **Language** | **TypeScript** | Suggested | Enforces strict typing for incident schemas, topology node/edge states, and recovery metrics payloads returned by FastAPI. |
| **Topology Visualization** | **React Flow (`@xyflow/react`)** | Baseline (README) | Renders the interactive service dependency graph (Inventory A/B, Order Service, Router, SQS, Payment), blast-radius highlights, and active failover routes. |
| **Styling & Components** | **Tailwind CSS + shadcn/ui** | Suggested | Enables rapid, consistent dashboard UI (status badges, incident timelines, guardrail toggles, **Simulate Flash Sale** action panel). |
| **Metrics Charts** | **Recharts** (or Tremor) | Suggested | Lightweight React charting for Baseline vs. AutoRecover comparisons (MTTD, MTTR, p50/p95 latency, checkout success rate). |
| **Data Fetching** | **TanStack Query (React Query)** | Suggested | Handles polling/refetching of live health, incident state, and topology updates from the FastAPI control plane cleanly. |
| **Hosting** | **AWS Amplify** | Baseline (README) | Zero-ops CI/CD and hosting for the Next.js dashboard within the AWS ecosystem. |

---

## 3. Control Plane Layer (`control-plane/`)

| Category | Technology | Status | Purpose & Rationale |
|---|---|---|---|
| **Language & Runtime** | **Python 3.12** | Baseline (README) | Matches AWS Lambda Python runtime, FastAPI, Boto3, and NetworkX in one unified language. |
| **API Framework** | **FastAPI** | Baseline (README) | High-performance async Python API with automatic OpenAPI docs for incidents, policies, topology, and simulation triggers. |
| **Serverless Adapter** | **Mangum** | Baseline (README) | Wraps the ASGI FastAPI app so it runs seamlessly inside AWS Lambda behind Amazon API Gateway. |
| **Dependency & Blast-Radius Engine** | **NetworkX** | Baseline (README) | Models the directed service dependency graph (`DiGraph`) to compute downstream/upstream blast radius and affected services during an incident. |
| **AWS SDK** | **Boto3** | Baseline (README) | Used by the Recovery Worker and FastAPI services to query CloudWatch, update DynamoDB routing config, and inspect SQS/Lambda states. |
| **Validation & Settings** | **Pydantic v2** | Suggested | Validates incident models, recovery policy definitions, guardrail parameters (retry limits, cooldown seconds), and API responses. |
| **Recovery Worker** | **AWS Lambda** | Baseline (README) | Triggered asynchronously by Amazon EventBridge on CloudWatch alarm state changes to run health checks, open circuit breakers, switch routes, and verify recovery. |
| **Structured Logging** | **AWS Lambda Powertools for Python** | Suggested | Adds structured JSON logging, correlation IDs (linking EventBridge → Incident → Recovery Action), and CloudWatch custom metrics. |

---

## 4. Workload Plane Layer (`workload/`)

| Category | Technology | Status | Purpose & Rationale |
|---|---|---|---|
| **Compute** | **AWS Lambda (Python 3.12)** | Baseline (README) | Runs `Order Service`, `Inventory Router` (or integrated routing module), `Inventory A (Primary)`, `Inventory B (Warm Standby)`, and `Payment Service` without managing container clusters. |
| **API Ingress** | **Amazon API Gateway (HTTP API)** | Baseline (README) | Low-latency HTTP entry point for checkout requests and synthetic flash-sale traffic. *(HTTP API is lower cost and lower latency than REST API for Lambda proxies.)* |
| **Database** | **Amazon DynamoDB** | Baseline (README) | Single-digit millisecond NoSQL store holding authoritative inventory counts and order records shared by both `Inventory A` and `Inventory B`, preventing split-brain state on failover. |
| **Async Queue** | **Amazon SQS (Standard Queue + DLQ)** | Baseline (README) | Decouples synchronous checkout acceptance from asynchronous `Payment Service` execution; adding a Dead-Letter Queue (DLQ) prevents poison-pill payment jobs from blocking recovery. |
| **Capacity Constraint Simulation** | **Lambda Reserved Concurrency + Artificial Latency / Fault Flags** | Suggested | As noted in `README.md`, Lambda exposes concurrency/throttles instead of CPU %. Configuring low reserved concurrency on `Inventory A` (plus optional DynamoDB/env fault-injection parameters) makes overload and throttling deterministic and reproducible. |

---

## 5. Infrastructure, Observability & Traffic Simulation (`infrastructure/`)

| Category | Technology | Status | Purpose & Rationale |
|---|---|---|---|
| **Infrastructure as Code (IaC)** | **AWS SAM (`template.yaml`)** | Baseline (README) | Declarative CloudFormation extension optimized for Lambda, API Gateway, DynamoDB, SQS, and EventBridge rules with built-in `sam local` and `sam deploy`. |
| **Monitoring & Alarms** | **Amazon CloudWatch (Metrics, Logs, Alarms)** | Baseline (README) | Tracks concurrent executions, throttles, errors, custom application latency (p50/p95), and triggers alarms when `Inventory A` or `Order Service` degrades. |
| **Event Bus** | **Amazon EventBridge** | Baseline (README) | Routes CloudWatch Alarm State Change events directly to the `Recovery Worker` Lambda with rule-based filtering. |
| **Traffic / Flash-Sale Generator** | **Python `asyncio` + `httpx` Lambda** (or **k6** / **Locust**) | Suggested | Triggered by the **Simulate Flash Sale** button on the dashboard. Running a lightweight async burst generator inside a dedicated Lambda or local k6 script guarantees reproducible Baseline vs. AutoRecover test runs. |

---

## 6. Suggested Data & Persistence Design (Amazon DynamoDB)

Using **Amazon DynamoDB** across both planes keeps infrastructure minimal while isolating workload state from control-plane state:

| Table (Suggested) | Plane | Key Purpose | Suggested Attributes |
|---|---|---|---|
| `autorecover-inventory` | Workload | Authoritative product stock shared by Inventory A & B | `sku` (PK), `available_qty`, `reserved_qty`, `updated_at` |
| `autorecover-orders` | Workload | Persisted customer orders & payment status | `order_id` (PK), `sku`, `qty`, `status`, `payment_status`, `created_at` |
| `autorecover-routing-config` | Control / Shared | Active inventory route & circuit-breaker flags read by Inventory Router | `service_name` (PK), `active_target` (`inventory-a` \| `inventory-b`), `circuit_breaker_state`, `cooldown_until`, `version` |
| `autorecover-incidents` | Control | Incident lifecycle, NetworkX blast radius, MTTD/MTTR timestamps | `incident_id` (PK), `root_service`, `affected_services`, `status`, `detected_at`, `recovered_at` |
| `autorecover-policies` | Control | Policy rules & guardrail thresholds | `policy_id` (PK), `condition_type`, `action`, `max_retries`, `cooldown_seconds` |
| `autorecover-audit-logs` | Control | Immutable timeline of health checks, actions, and verification outcomes | `incident_id` (PK), `timestamp` (SK), `actor`, `action`, `result` |

---

## 7. Local Development, Testing & CI/CD (Suggested)

| Layer | Suggested Tooling | Purpose |
|---|---|---|
| **Python Packaging & Linting** | **uv** (or `pip` + `venv`) + **Ruff** | Fast dependency resolution for FastAPI/NetworkX/Boto3 and consistent linting/formatting across `control-plane/` and `workload/`. |
| **Backend Unit & Policy Testing** | **pytest** + **moto** | Unit-test NetworkX blast-radius traversal, guardrail logic (retry limits, cooldowns, idempotency), and DynamoDB/SQS interactions offline via `moto` AWS mocks. |
| **Local AWS Emulation** | **AWS SAM CLI** (`sam local`) or **LocalStack** | Validate SAM templates, API Gateway routing, and EventBridge → Lambda triggers locally before deploying to AWS. |
| **Frontend Checks & E2E** | **ESLint** + **Playwright** | Verify dashboard topology rendering, **Simulate Flash Sale** flow, and live incident timeline updates. |
| **CI/CD** | **GitHub Actions** + **AWS SAM CLI** + **AWS Amplify** | Run `pytest` and `ruff` on PRs, deploy backend stacks via `sam deploy`, and auto-publish `frontend/` via Amplify. |

---

## 8. Trade-Offs & Post-Hackathon Evolution Path

The baseline stack prioritizes **rapid deployment, low operational overhead, and deterministic demos**. If AutoRecover evolves beyond a serverless hackathon prototype into a multi-environment enterprise control plane, the following upgrade paths fit naturally without changing the core architecture:

| Area | Current Hackathon Choice | Future Production Upgrade | When to Upgrade |
|---|---|---|---|
| **Workload Compute** | AWS Lambda (with simulated capacity constraints) | Amazon ECS / EKS + ALB / AWS App Mesh or Cloud Map | When monitoring long-lived microservices, containers, or real CPU/memory pressure. |
| **Recovery Orchestration** | Single Recovery Worker Lambda + DynamoDB state | **AWS Step Functions** | When recovery policies require multi-step branching workflows, parallel rollbacks, or human-approval pauses. |
| **Telemetry & Tracing** | Amazon CloudWatch Metrics & Alarms | **OpenTelemetry + AWS X-Ray / Managed Prometheus & Grafana** | When distributed trace propagation across dozens of microservices is needed for automated root-cause discovery. |
| **Dependency Discovery** | Static/configured NetworkX graph | Dynamic topology built from OpenTelemetry/X-Ray service maps | When service dependencies change frequently across deployments. |
| **Infrastructure as Code** | AWS SAM | **Terraform** or **AWS CDK** | When managing multi-account, multi-region, or non-serverless cloud resources. |
