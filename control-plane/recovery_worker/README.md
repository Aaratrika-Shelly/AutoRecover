# AutoRecover Recovery Worker (Event Ingestion)

Consumes `CloudWatch Alarm State Change` events delivered by Amazon EventBridge, validates and normalizes them into `NormalisedIncidentEvent` (`docs/schemas.md`), deduplicates at-least-once deliveries using lease-based DynamoDB state (`autorecover-event-dedup`), and exposes the `EventProcessor` hook for recovery orchestration (Issue #15).

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `EVENT_DEDUP_TABLE` | `autorecover-event-dedup` | DynamoDB deduplication table (`PK: dedup_key`) |
| `DEDUP_TTL_SECONDS` | `900` | Deduplication window TTL in seconds |
| `LEASE_SECONDS` | `60` | In-flight processing lease timeout in seconds |
| `ALARM_PREFIX` | `autorecover-` | Alarm name prefix handled by this worker |
| `ALARM_MAPPING_JSON` | *(unset)* | Optional JSON overrides mapping alarm names to `{root_service, failure_type, severity}` |
| `LOG_LEVEL` | `INFO` | Structured logger level |

## Running Tests

```bash
pytest control-plane/recovery_worker/tests
```
