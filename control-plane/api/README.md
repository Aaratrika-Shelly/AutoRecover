# AutoRecover Incident Management API

Dashboard-facing, read-only Control-Plane FastAPI service (packaged for AWS Lambda via Mangum) exposing incidents, append-only audit timelines, and recovery action history from DynamoDB.

## Endpoints Implemented (Issue #16)

| Method & Path | Purpose |
|---|---|
| `GET /api/v1/incidents` | Paginated bounded listing via `gsi-status-updated` (`status`, `root_service`, `severity`, `limit`, `next_token`) |
| `GET /api/v1/incidents/{incident_id}` | Incident record + chronological append-only `audit_logs` |
| `GET /api/v1/incidents/{incident_id}/actions` | Paginated recovery history via `gsi-incident-id` (attempts + suppressed `REJECTED` decisions) |
| `GET /api/v1/recovery/actions/{action_id}` | Individual recovery action detail |

### Intentionally Out of Scope / Pending Dependencies

- `POST /api/v1/recovery/actions` is **not** implemented yet because the Recovery Policy Engine (`#14`, PR #28) and Recovery Worker (`#15`) are not merged into `main`. It will be wired strictly through that workflow so operator actions never bypass recovery guardrails.
- `GET /api/v1/health`, `/services`, `/dependency-graph`, `/routing/inventory`, and `/metrics` are reserved for their respective issues/PRs.

## DynamoDB Access Patterns (No Table Scans)

- **`autorecover-incidents`** (`PK: incident_id`, single GSI `gsi-status-updated`: `PK: status`, `SK: updated_at`)
  - Single-status listing runs one bounded `Query` (`ScanIndexForward=False`, `Limit=limit`).
  - Unfiltered listing queries each canonical status partition on `gsi-status-updated` with `Limit=limit`, merge-sorts descending by `(updated_at, incident_id)`, and encodes per-partition continuation keys in `next_token`.
  - Secondary filters (`root_service`, `severity`) apply strictly to the bounded query result set. Filtered pages may return fewer than `limit` items while `next_token` is non-null.
  - Strictly **1 GSI** is defined for incident listing.
- **`autorecover-audit-logs`** (`PK: incident_id`, `SK: occurred_at#audit_id`) — chronological `Query` (`ScanIndexForward=True`).
- **`autorecover-recovery-actions`** (`PK: action_id`, GSI `gsi-incident-id`: `PK: incident_id`, `SK: requested_at`) — aligned with PR #28 (`control-plane/recovery_policy/`). Exposes `REQUESTED`, `RUNNING`, `SUCCEEDED`, `FAILED`, and `REJECTED` (suppressed evaluations with `attempt_number: 0` and optional `suppression_reason`).

## Authentication

All implemented read endpoints fail closed and require either:
- `X-Dashboard-API-Key` matching `DASHBOARD_API_KEY`, or
- `X-Operator-API-Key` matching `OPERATOR_API_KEY` (verified with `hmac.compare_digest`).

The reusable `require_operator_auth` dependency rejects dashboard-only keys with `403 FORBIDDEN` and missing/invalid credentials with `401 UNAUTHORIZED`.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `INCIDENTS_TABLE` | `autorecover-incidents` | DynamoDB incidents table |
| `AUDIT_LOGS_TABLE` | `autorecover-audit-logs` | DynamoDB append-only audit logs table |
| `RECOVERY_ACTIONS_TABLE` | `autorecover-recovery-actions` | DynamoDB recovery actions table |
| `INCIDENTS_STATUS_GSI` | `gsi-status-updated` | Incident status GSI name |
| `ACTIONS_INCIDENT_GSI` | `gsi-incident-id` | Recovery action incident GSI name |
| `DASHBOARD_API_KEY` | `""` | Shared secret for dashboard reads (fail-closed) |
| `OPERATOR_API_KEY` | `""` | Shared secret for operator endpoints (fail-closed) |
| `LOG_LEVEL` | `INFO` | Logging level |

## Error Handling & Polling

- Every error (including FastAPI `422` validation errors, `401`/`403`, `404`, and `500`/`503`) uses the unified envelope from `docs/api-contracts.md` §3 (`{"error": {"code", "message", "request_id", "details"}}`).
- Designed for lightweight periodic REST polling (~2s interval): list responses omit nested recovery action histories and audit timelines. No WebSockets or stale caches are introduced.

## Running Tests Locally

```bash
cd control-plane/api
python3 -m pip install -r requirements-dev.txt
pytest -v
```
