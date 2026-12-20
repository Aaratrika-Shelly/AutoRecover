# AutoRecover Recovery Worker

Orchestrates automated failure detection, dependency blast-radius analysis, deterministic policy evaluation, inventory failover execution, and checkout-path post-recovery verification (`Aaratrika-Shelly/AutoRecover#11`, `#15`).

## Responsibilities

1. **Event Ingestion & Deduplication (`app/event_normalizer.py`, `app/deduplication.py`)** — Validates EventBridge `CloudWatch Alarm State Change` events, normalizes them into `NormalisedIncidentEvent`, and enforces lease-based DynamoDB deduplication (`autorecover-event-dedup`).
2. **Blast-Radius & Policy Integration (`app/module_loader.py`, `app/orchestrator.py`)** — Invokes `BlastRadiusAnalyzer` (`control-plane/dependency_graph`) and `RecoveryPolicyEvaluator` (`control-plane/recovery_policy`) directly via isolated module loading.
3. **Concurrency-Safe Failover (`app/repositories.py`, `app/executor.py`)** — Acquires an optimistic service lock in `autorecover-routing-config`, opens the degraded active target's circuit breaker first, verifies standby Lambda `health_check`, and conditionally flips `active_inventory`.
4. **Post-Recovery Verification (`app/executor.py`)** — Validates routing state, target Lambda health, and an HTTP checkout request through `WORKLOAD_CHECKOUT_URL` with bounded timeouts before transitioning the incident to `RECOVERED`. Failed verifications escalate to `MANUAL_INTERVENTION_REQUIRED` without ping-ponging routes.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `EVENT_DEDUP_TABLE` | `autorecover-event-dedup` | DynamoDB deduplication table (`PK: dedup_key`) |
| `DEDUP_TTL_SECONDS` | `900` | Deduplication window TTL in seconds |
| `LEASE_SECONDS` | `60` | In-flight processing lease timeout in seconds |
| `ALARM_PREFIX` | `autorecover-` | Alarm name prefix handled by this worker |
| `ALARM_MAPPING_JSON` | *(unset)* | Optional JSON overrides mapping alarm names to `{root_service, failure_type, severity}` |
| `ROUTING_TABLE` | `autorecover-routing-config` | Shared inventory routing configuration table |
| `ROUTING_CONFIG_ID` | `inventory-routing` | Routing configuration partition key |
| `INCIDENTS_TABLE` | `autorecover-incidents` | Control-plane incident lifecycle table |
| `INCIDENTS_STATUS_GSI` | `gsi-status-updated` | Incident status/timestamp GSI |
| `AUDIT_LOGS_TABLE` | `autorecover-audit-logs` | Append-only audit log table |
| `ACTIONS_TABLE` | `autorecover-recovery-actions` | Recovery action history table |
| `ACTIONS_INCIDENT_GSI` | `gsi-incident-id` | Recovery actions incident GSI |
| `POLICIES_TABLE` | `autorecover-policies` | Recovery policy definitions table |
| `GUARDRAILS_TABLE` | `autorecover-policy-guardrails` | Atomic cooldown/retry guardrail state table |
| `INVENTORY_A_FUNCTION` | `autorecover-inventory-a` | Inventory Service A Lambda name/ARN |
| `INVENTORY_B_FUNCTION` | `autorecover-inventory-b` | Inventory Service B Lambda name/ARN |
| `WORKLOAD_CHECKOUT_URL` | `""` | Workload API Gateway `POST /api/v1/checkout` URL for post-recovery verification |
| `VERIFICATION_SKU` | `SKU-123` | SKU used in verification checkout probe |
| `VERIFICATION_TIMEOUT_SECONDS` | `5.0` | Per-attempt HTTP verification timeout |
| `VERIFICATION_MAX_ATTEMPTS` | `2` | Maximum HTTP verification attempts |
| `HEALTH_CHECK_TIMEOUT_SECONDS` | `5.0` | Lambda `health_check` client timeout |
| `RECOVERY_LOCK_SECONDS` | `60` | Service-level recovery lock lease duration |
| `DEFAULT_COOLDOWN_SECONDS` | `60` | Default cooldown window for policy/routing guardrails |
| `DEFAULT_MAX_RETRIES` | `2` | Default per-incident recovery retry limit |
| `LOG_LEVEL` | `INFO` | Structured logger level |

## Running Tests

```bash
.venv/bin/pytest -v control-plane/recovery_worker/tests
```
