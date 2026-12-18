# AutoRecover API Contracts

**Status:** Initial draft for team review\
**Version:** 0.1\
**Purpose:** Define the HTTP interface between the dashboard, control
plane, and workload services.

> These are proposed MVP endpoints. Confirm ownership, deployment paths,
> and exact payloads with the team before implementation.
> EventBridge-to-Lambda delivery is an event integration, not an HTTP
> endpoint.

## 1. General conventions

-   Base path: `/api/v1` for control-plane APIs.
-   Content type: `application/json`.
-   JSON field names: `snake_case`.
-   Timestamps: UTC ISO 8601 / RFC 3339.
-   Use standard HTTP status codes.
-   IDs are opaque strings.
-   The API must not expose credentials, secrets, or sensitive payment
    data.
-   Authentication/authorisation is an open deployment decision and must
    be resolved before exposing the API publicly.

## 2. Common error response

All API errors should use a consistent envelope:

``` json
{
  "error": {
    "code": "SERVICE_UNAVAILABLE",
    "message": "The requested service is currently unavailable",
    "request_id": "req-001",
    "details": {}
  }
}
```

  -----------------------------------------------------------------------
  HTTP status                         Meaning
  ----------------------------------- -----------------------------------
  `400`                               Malformed request or invalid
                                      parameter

  `401`                               Authentication required or invalid

  `403`                               Caller is not authorised

  `404`                               Resource does not exist

  `409`                               State conflict, such as stale
                                      routing version or conflicting
                                      action

  `422`                               Valid JSON but invalid
                                      data/semantics

  `429`                               Rate limit exceeded

  `500`                               Unexpected server error

  `503`                               Required dependency unavailable
  -----------------------------------------------------------------------

Do not return internal stack traces to API clients.

## 3. Control-plane endpoints

### 3.1 Health check

`GET /api/v1/health`

Purpose: Check whether the Recovery API is responding.

Example response (`200 OK`):

``` json
{
  "status": "healthy",
  "service": "autorecover-api",
  "timestamp": "2026-12-18T09:00:00Z"
}
```

This endpoint reports API process health. It should not claim that every
AWS dependency or workload service is healthy.

### 3.2 List services

`GET /api/v1/services`

Purpose: Retrieve known services and their latest known health state.

Example response (`200 OK`):

``` json
{
  "services": [
    {
      "id": "order-service",
      "name": "Order Service",
      "type": "workload",
      "health": "healthy"
    },
    {
      "id": "inventory-a",
      "name": "Inventory A",
      "type": "workload",
      "health": "unhealthy"
    }
  ]
}
```

### 3.3 Retrieve dependency graph

`GET /api/v1/dependency-graph`

Purpose: Retrieve nodes and directed edges for dashboard rendering and
dependency analysis.

Example response (`200 OK`):

``` json
{
  "nodes": [
    {
      "id": "order-service",
      "name": "Order Service",
      "type": "workload",
      "health": "healthy"
    },
    {
      "id": "inventory-a",
      "name": "Inventory A",
      "type": "workload",
      "health": "unhealthy"
    }
  ],
  "edges": [
    {
      "source": "order-service",
      "target": "inventory-a",
      "relationship": "depends_on"
    }
  ]
}
```

The edge direction and relationship semantics are defined in
`schemas.md`.

### 3.4 List incidents

`GET /api/v1/incidents`

Purpose: Retrieve incidents for the dashboard.

Proposed optional query parameters:

-   `status`: filter by incident status.
-   `service_id`: filter by affected service.
-   `limit`: maximum number of records to return.

Example response (`200 OK`):

``` json
{
  "incidents": [
    {
      "incident_id": "inc-001",
      "affected_service": "inventory-a",
      "failure_type": "HIGH_LATENCY",
      "severity": "HIGH",
      "status": "RECOVERING",
      "detected_at": "2026-12-18T09:00:00Z",
      "updated_at": "2026-12-18T09:01:00Z"
    }
  ],
  "next_token": null
}
```

Pagination format should be finalised with the chosen DynamoDB access
pattern. Do not assume offset pagination.

### 3.5 Retrieve one incident

`GET /api/v1/incidents/{incident_id}`

Purpose: Retrieve the incident details and current lifecycle state.

Example response (`200 OK`):

``` json
{
  "incident": {
    "incident_id": "inc-001",
    "affected_service": "inventory-a",
    "failure_type": "HIGH_LATENCY",
    "severity": "HIGH",
    "status": "VERIFYING",
    "detected_at": "2026-12-18T09:00:00Z",
    "updated_at": "2026-12-18T09:01:02Z",
    "blast_radius": ["inventory-router", "order-service"],
    "recovery_action_id": "act-001"
  }
}
```

### 3.6 Retrieve inventory routing configuration

`GET /api/v1/routing/inventory`

Purpose: Return the current inventory routing configuration for
display/inspection.

Example response (`200 OK`):

``` json
{
  "config_id": "inventory-routing",
  "active_inventory": "inventory-b",
  "standby_inventory": "inventory-a",
  "version": 2,
  "updated_at": "2026-12-18T09:01:02Z",
  "updated_by": "recovery-worker",
  "reason": "Failover after inventory-a became unhealthy"
}
```

This endpoint is read-only for dashboard use. The Recovery Worker
remains responsible for changing routing configuration.

### 3.7 Request a recovery action

`POST /api/v1/recovery/actions`

Purpose: Submit an explicitly requested recovery action. This endpoint
is for an authorised operator/control-plane caller; automatic
alarm-triggered recovery may invoke the Recovery Worker internally
without calling this HTTP endpoint.

Example request:

``` json
{
  "incident_id": "inc-001",
  "action_type": "INVENTORY_FAILOVER",
  "target_service": "inventory-b",
  "idempotency_key": "inc-001-inventory-failover"
}
```

Example accepted response (`202 Accepted`):

``` json
{
  "action_id": "act-001",
  "incident_id": "inc-001",
  "status": "REQUESTED",
  "message": "Recovery action accepted for execution"
}
```

Possible errors:

-   `404`: incident or target service does not exist.
-   `409`: incident is in an incompatible state or an equivalent action
    is already active.
-   `422`: action type or target is invalid.
-   `503`: recovery execution cannot currently be accepted.

Acceptance means the request was queued/recorded, not that recovery
succeeded. The client should retrieve the incident/action state to
observe progress.

## 4. Workload service interface: Inventory Router

The README establishes that the Order Service calls the Inventory
Router, but does not yet define its exact interface. The following is a
proposed internal HTTP contract for team approval.

### 4.1 Reserve inventory

`POST /internal/v1/inventory/reservations`

Example request:

``` json
{
  "order_id": "order-001",
  "items": [
    {
      "sku": "SKU-123",
      "quantity": 2
    }
  ],
  "idempotency_key": "order-001-reservation"
}
```

Example success response (`200 OK`):

``` json
{
  "reservation_id": "res-001",
  "status": "RESERVED",
  "items": [
    {
      "sku": "SKU-123",
      "quantity": 2
    }
  ]
}
```

Example insufficient-inventory response (`409 Conflict`):

``` json
{
  "error": {
    "code": "INSUFFICIENT_INVENTORY",
    "message": "Requested quantity is not available",
    "request_id": "req-002",
    "details": {
      "sku": "SKU-123"
    }
  }
}
```

The Inventory Router should return a stable response contract regardless
of whether Inventory A or Inventory B handled the request. It should not
expose internal routing details unless explicitly needed for
diagnostics.

### 4.2 Release reservation

`POST /internal/v1/inventory/reservations/{reservation_id}/release`

Purpose: Release a reservation when the agreed checkout workflow needs
compensation, for example if order creation fails after reservation.
Exact compensation rules must be agreed by the workload team.

Example success response (`200 OK`):

``` json
{
  "reservation_id": "res-001",
  "status": "RELEASED"
}
```

## 5. Order Service interface

The README requires a checkout endpoint but does not specify its
payload. The following is a proposed MVP contract for the workload team
to approve.

### 5.1 Create checkout/order

`POST /api/v1/checkout`

Example request:

``` json
{
  "customer_id": "customer-001",
  "items": [
    {
      "sku": "SKU-123",
      "quantity": 2
    }
  ],
  "idempotency_key": "checkout-request-001"
}
```

Example accepted response (`202 Accepted` if payment is asynchronous):

``` json
{
  "order_id": "order-001",
  "status": "PENDING_PAYMENT",
  "reservation_id": "res-001",
  "message": "Order accepted; payment processing is pending"
}
```

Possible business outcomes:

-   `201 Created` or `202 Accepted`: order created/accepted, depending
    on the agreed payment semantics.
-   `400 Bad Request`: malformed request.
-   `409 Conflict`: insufficient inventory or idempotency conflict.
-   `422 Unprocessable Entity`: invalid item/quantity/customer data.
-   `503 Service Unavailable`: required downstream service unavailable.

The Order Service must not report an order as confirmed/paid merely
because a payment job was added to SQS. The team must define whether the
initial response means "order accepted" or "order confirmed."

## 6. Event integration (not HTTP)

CloudWatch alarm state changes are delivered through EventBridge to the
Recovery Worker. The provider event should be normalised into the
`Normalised incident event` schema in `schemas.md`.

The team must document: - Which CloudWatch alarms are in scope. - Which
EventBridge event patterns match them. - How duplicate deliveries are
handled. - How malformed or unsupported events are recorded. - What
happens when the Recovery Worker fails.

Do not make the frontend or Order Service consume raw CloudWatch events.

## 7. Contract ownership

  Contract                          Primary owner to confirm
  --------------------------------- -----------------------------------------
  Checkout request/response         Workload / Order Service owner
  Inventory reservation interface   Inventory Router owner
  Routing configuration             Workload + Recovery Worker owners
  Incident/event schema             Control-plane owner
  Dependency graph schema           Control-plane + frontend owners
  Dashboard-facing API              Control-plane + frontend owners
  EventBridge event mapping         Infrastructure + Recovery Worker owners

## 8. Open questions before implementation

1.  Is the Inventory Router an HTTP service, a Lambda function, or a
    library called by Order Service?
2.  Does checkout return `201` or `202`, and what exactly does the
    response promise?
3.  What is the compensation behaviour if inventory is reserved but
    order persistence fails?
4.  Does the Recovery API expose manual recovery actions in the MVP?
5.  What authentication mechanism protects control-plane and internal
    workload endpoints?
6.  What pagination and filtering behaviour is required for incidents?
7.  What are the exact health-check and verification endpoints for
    workload services?

Resolve these with the relevant contributors before treating this draft
as a frozen contract.
