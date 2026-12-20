# AutoRecover Incident Management & Control-Plane API

Dashboard-facing and operator Control-Plane FastAPI service (packaged for AWS Lambda via Mangum) exposing service health, dependency topology, inventory routing configuration, bounded incident queries, append-only audit timelines, recovery action history, guardrailed manual recovery actions, evaluation metrics, and flash-sale simulation controls.

## Endpoints Implemented (Issue #16)

| Method & Path | Auth | Purpose |
|---|---|---|
| `GET /api/v1/health` | Dashboard/Operator | Control-Plane API process health |
| `GET /api/v1/services` | Dashboard/Operator | Workload/control-plane services and observed health |
| `GET /api/v1/dependency-graph` | Dashboard/Operator | NetworkX dependency topology with active routing metadata |
| `GET /api/v1/routing/inventory` | Dashboard/Operator | Read-only active/standby inventory routing configuration |
| `GET /api/v1/incidents` | Dashboard/Operator | Paginated bounded listing via `gsi-status-updated` (`status`, `root_service`, `severity`, `limit`, `next_token`) |
| `GET /api/v1/incidents/{incident_id}` | Dashboard/Operator | Incident record + chronological append-only `audit_logs` |
| `GET /api/v1/incidents/{incident_id}/actions` | Dashboard/Operator | Paginated recovery history via `gsi-incident-id` (attempts + suppressed `REJECTED` decisions) |
| `GET /api/v1/recovery/actions/{action_id}` | Dashboard/Operator | Individual recovery action detail |
| `POST /api/v1/recovery/actions` | Operator only | Guardrailed manual recovery action validated via `RecoveryPolicyEvaluator` and dispatched to `RecoveryWorkerFunction` (`202 Accepted`) |
| `GET /api/v1/metrics` | Dashboard/Operator | Baseline vs. AutoRecover evaluation run metrics (`run_id`, `mode`) |
| `GET /api/v1/simulations/flash-sale` | Dashboard/Operator | Latest flash-sale simulation status |
| `POST /api/v1/simulations/flash-sale` | Operator only | Start/persist a flash-sale simulation run (`202 Accepted`) |
| `POST /api/v1/simulations/flash-sale/stop` | Operator only | Stop an active flash-sale simulation run |

## DynamoDB Access Patterns (No Table Scans)

- **`autorecover-incidents`** (`PK: incident_id`, single GSI `gsi-status-updated`: `PK: status`, `SK: updated_at`)
  - Single-status listing runs one bounded `Query` (`ScanIndexForward=False`, `Limit=limit`).
  - Unfiltered listing queries each canonical status partition on `gsi-status-updated` with `Limit=limit`, merge-sorts descending by `(updated_at, incident_id)`, and encodes per-partition continuation keys in `next_token`.
  - Secondary filters (`root_service`, `severity`) apply strictly to the bounded query result set.
  - Strictly **1 GSI** is defined for incident listing.
- **`autorecover-audit-logs`** (`PK: incident_id`, `SK: occurred_at#audit_id`) — chronological `Query` (`ScanIndexForward=True`) and append-only `PutItem` for operator requests.
- **`autorecover-recovery-actions`** (`PK: action_id`, GSI `gsi-incident-id`: `PK: incident_id`, `SK: requested_at`) — queries history and reserves operator-triggered `REQUESTED` actions through `RecoveryPolicyEvaluator`.
- **`autorecover-evaluation-runs`** (`PK: run_id`, GSI `gsi-mode-started`: `PK: mode`, `SK: started_at`) — queries metrics and simulation runs without table scans.

## Authentication

All endpoints fail closed:
- Dashboard read endpoints accept `X-Dashboard-API-Key` or `X-Operator-API-Key` (verified with `hmac.compare_digest`).
- Operator endpoints (`POST /api/v1/recovery/actions`, `POST /api/v1/simulations/flash-sale*`) require `X-Operator-API-Key` (`require_operator_auth`), rejecting dashboard-only keys with `403 FORBIDDEN` and missing/invalid credentials with `401 UNAUTHORIZED`.

## Running Tests Locally

```bash
cd control-plane/api
../../.venv/bin/pytest -v
```
