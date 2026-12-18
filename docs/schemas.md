# AutoRecover Shared Schemas

**Status:** Initial draft for team review\
**Version:** 0.1\
**Purpose:** Define logical data structures shared by workload,
control-plane, and frontend components.

> These are logical JSON contracts. They do not prescribe a physical
> DynamoDB table/key design. The team must approve the fields and then
> map them to storage.

## 1. Conventions

-   JSON property names use `snake_case`.
-   Timestamps use UTC ISO 8601 / RFC 3339 strings,
    e.g. `2026-12-18T09:00:00Z`.
-   IDs are opaque strings. Producers generate them; consumers must not
    infer meaning from their format.
-   Enum values are uppercase strings.
-   Fields marked **required** must be present. Optional fields may be
    omitted when unknown.
-   Unknown additional fields should be ignored by consumers where
    practical, to support compatible schema evolution.
-   Do not put secrets, credentials, payment-card data, or personal data
    into incident/audit payloads.

## 2. Inventory routing configuration

Represents which inventory service should receive new requests.

``` json
{
  "config_id": "inventory-routing",
  "active_inventory": "inventory-a",
  "standby_inventory": "inventory-b",
  "version": 1,
  "updated_at": "2026-12-18T09:00:00Z",
  "updated_by": "initial-deployment",
  "reason": "initial configuration"
}
```

  ---------------------------------------------------------------------------------
  Field                 Type                          Required Meaning
  --------------------- ---------------- --------------------- --------------------
  `config_id`           string                             Yes Stable identifier
                                                               for this routing
                                                               configuration

  `active_inventory`    string                             Yes Service ID receiving
                                                               new inventory
                                                               requests

  `standby_inventory`   string                             Yes Alternate service
                                                               ID, if configured

  `version`             integer                            Yes Monotonically
                                                               increasing version
                                                               used for conditional
                                                               updates

  `updated_at`          timestamp                          Yes Last update time

  `updated_by`          string                             Yes Component/operator
                                                               that made the update

  `reason`              string                              No Human-readable
                                                               reason for the
                                                               change
  ---------------------------------------------------------------------------------

**Update rule:** The Recovery Worker should update the configuration
using optimistic concurrency (for example, a conditional write against
the expected `version`). It should not blindly overwrite a newer
configuration.

**Router rule:** The Inventory Router reads the active service ID and
routes new requests to it. The team must define whether the router reads
on every request or caches the value, and how cached values are
refreshed.

## 3. Service node

Represents one application or control-plane service in the dependency
graph.

``` json
{
  "id": "inventory-a",
  "name": "Inventory A",
  "type": "workload",
  "health": "unhealthy",
  "metadata": {
    "role": "primary"
  }
}
```

  --------------------------------------------------------------------------
  Field            Type                          Required Meaning
  ---------------- ---------------- --------------------- ------------------
  `id`             string                             Yes Stable unique
                                                          service identifier

  `name`           string                             Yes Display name

  `type`           string                             Yes Suggested values:
                                                          `workload`,
                                                          `control_plane`,
                                                          `aws_managed`

  `health`         string                             Yes `healthy`,
                                                          `degraded`,
                                                          `unhealthy`,
                                                          `unknown`

  `metadata`       object                              No Non-sensitive
                                                          service-specific
                                                          attributes
  --------------------------------------------------------------------------

Health is an observed state and may become stale. Include observation
time in the service-health API response or associated metadata if the
frontend needs to display freshness.

## 4. Dependency edge and graph

An edge describes a directed dependency. The direction is important:

**`source` depends on `target`.**

``` json
{
  "source": "order-service",
  "target": "inventory-router",
  "relationship": "depends_on"
}
```

A graph is represented as:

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
      "id": "inventory-router",
      "name": "Inventory Router",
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

  -------------------------------------------------------------------------
  Field            Type                          Required Meaning
  ---------------- ---------------- --------------------- -----------------
  `nodes`          array of service                   Yes Services
                   nodes                                  represented in
                                                          the graph

  `edges`          array of                           Yes Directed
                   dependency edges                       relationships
                                                          between services

  `source`         string                             Yes ID of the service
                                                          with the
                                                          dependency

  `target`         string                             Yes ID of the service
                                                          being depended on

  `relationship`   string                             Yes Suggested values:
                                                          `depends_on`,
                                                          `routes_to`,
                                                          `publishes_to`,
                                                          `consumes_from`
  -------------------------------------------------------------------------

**Graph rules:**

-   Every edge's `source` and `target` must refer to an existing node.
-   `depends_on` means the source requires the target for the relevant
    operation.
-   `routes_to` describes routing and may change during failover.
-   Do not infer that every edge has identical failure-propagation
    semantics. Analysis rules must account for the relationship type.
-   The graph should not contain duplicate identical edges.

## 5. Incident record

Represents a detected failure or abnormal condition.

``` json
{
  "incident_id": "inc-001",
  "affected_service": "inventory-a",
  "failure_type": "HIGH_LATENCY",
  "severity": "HIGH",
  "status": "DETECTED",
  "detected_at": "2026-12-18T09:00:00Z",
  "updated_at": "2026-12-18T09:00:00Z",
  "summary": "Inventory A latency exceeded the configured threshold",
  "blast_radius": ["inventory-router", "order-service"]
}
```

  ----------------------------------------------------------------------------------
  Field                  Type                          Required Meaning
  ---------------------- ---------------- --------------------- --------------------
  `incident_id`          string                             Yes Unique incident
                                                                identifier

  `affected_service`     string                             Yes Service identified
                                                                as the failure
                                                                source

  `failure_type`         string                             Yes Suggested values:
                                                                `HIGH_LATENCY`,
                                                                `UNAVAILABLE`,
                                                                `HIGH_ERROR_RATE`,
                                                                `THROTTLING`,
                                                                `QUEUE_BACKLOG`,
                                                                `UNKNOWN`

  `severity`             string                             Yes `LOW`, `MEDIUM`,
                                                                `HIGH`, `CRITICAL`

  `status`               string                             Yes Incident lifecycle
                                                                state

  `detected_at`          timestamp                          Yes Time the incident
                                                                was detected

  `updated_at`           timestamp                          Yes Last incident update

  `summary`              string                              No Human-readable
                                                                explanation

  `blast_radius`         array of strings                    No IDs of services
                                                                identified as
                                                                affected

  `recovery_action_id`   string                              No Associated recovery
                                                                action, if one is
                                                                selected

  `resolved_at`          timestamp                           No Time recovery was
                                                                verified
  ----------------------------------------------------------------------------------

### Incident lifecycle

Suggested states:

-   `DETECTED`: Failure condition detected.
-   `DIAGNOSING`: Incident is being analysed.
-   `RECOVERING`: A recovery action is in progress.
-   `VERIFYING`: Recovery action ran; application health is being
    checked.
-   `RECOVERED`: Verification criteria passed.
-   `FAILED`: Recovery or verification failed.
-   `ESCALATED`: No safe automated action is available or human
    intervention is required.

Allowed transitions should be enforced by the Incident Manager. At
minimum, terminal states should not silently return to an active state;
a subsequent failure should normally create a new incident or an
explicitly linked recurrence.

## 6. Normalised incident event

CloudWatch/EventBridge event payloads can vary by source and event type.
The Recovery Worker should translate incoming provider events into this
internal representation before passing them to incident logic.

``` json
{
  "event_id": "evt-001",
  "event_type": "SERVICE_HEALTH_CHANGED",
  "source": "aws.cloudwatch",
  "occurred_at": "2026-12-18T09:00:00Z",
  "service_id": "inventory-a",
  "failure_type": "HIGH_LATENCY",
  "severity": "HIGH",
  "details": {
    "alarm_name": "inventory-a-high-latency",
    "alarm_state": "ALARM"
  }
}
```

  Field            Type          Required Meaning
  ---------------- ----------- ---------- -----------------------------------------
  `event_id`       string             Yes Unique event identifier
  `event_type`     string             Yes Normalised event category
  `source`         string             Yes Originating system
  `occurred_at`    timestamp          Yes Time the source event occurred
  `service_id`     string             Yes Service associated with the event
  `failure_type`   string             Yes Normalised failure category
  `severity`       string             Yes Normalised severity
  `details`        object              No Relevant non-sensitive provider details

Consumers should tolerate duplicate event delivery. EventBridge and
downstream event processing should be treated as at-least-once unless
the deployed configuration and service guarantees establish otherwise.

## 7. Recovery action and execution result

A recovery action describes the intended operation. An execution result
records what happened.

### Recovery action

``` json
{
  "action_id": "act-001",
  "incident_id": "inc-001",
  "action_type": "INVENTORY_FAILOVER",
  "target_service": "inventory-b",
  "status": "REQUESTED",
  "requested_at": "2026-12-18T09:01:00Z",
  "idempotency_key": "inc-001-inventory-failover"
}
```

Suggested `action_type` values for the MVP:

-   `INVENTORY_FAILOVER`
-   `OPEN_CIRCUIT_BREAKER`
-   `QUEUE_BACKLOG_MITIGATION`
-   `TRAFFIC_THROTTLING`

Suggested action states:

-   `REQUESTED`
-   `RUNNING`
-   `SUCCEEDED`
-   `FAILED`
-   `REJECTED`

### Execution result

``` json
{
  "action_id": "act-001",
  "status": "SUCCEEDED",
  "started_at": "2026-12-18T09:01:00Z",
  "completed_at": "2026-12-18T09:01:02Z",
  "message": "Routing configuration updated to inventory-b"
}
```

A successful action execution is not equivalent to a recovered incident.
The incident remains `VERIFYING` until application-level verification
passes.

## 8. Audit record

``` json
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
    "new_active_inventory": "inventory-b"
  }
}
```

Audit records should be append-only from the application's perspective.
Do not store credentials or secrets in `details`.

## 9. Schema evolution

-   Additive optional fields are preferred for backward-compatible
    changes.
-   Changing a field's type or meaning requires coordination and a
    documented versioning/migration plan.
-   Producers and consumers should be updated together when a change is
    not backward-compatible.
-   Keep representative examples and validation tests alongside the
    documentation.
