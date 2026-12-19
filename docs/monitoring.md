# AutoRecover — CloudWatch & EventBridge Monitoring Integration

**Issue:** `Aaratrika-Shelly/AutoRecover#11`

This document describes the workload metrics, CloudWatch alarms, EventBridge routing, delivery failure handling, and Recovery Worker event normalization implemented for AutoRecover.

---

## 1. Workload Custom Metrics (CloudWatch EMF)

`workload/inventory_service/app/metrics.py` emits single-line **CloudWatch Embedded Metric Format (EMF)** JSON logs to stdout/CloudWatch Logs without synchronous `put_metric_data()` API calls in the request path.

- **Namespace:** `AutoRecover/Workload`
- **Dimensions:** `["ServiceId", "Operation"]`
- **Storage Resolution:** `1` (1-second high-resolution metrics enabling 10-second alarms)

| Metric Name | Unit | Description |
|---|---|---|
| `OperationLatencyMs` | `Milliseconds` | End-to-end handler execution duration |
| `OperationErrorCount` | `Count` | `1` when an unexpected internal failure (`500`) occurs |
| `InsufficientInventoryCount` | `Count` | `1` when reservation fails with `INSUFFICIENT_INVENTORY` (`409`) |
| `RequestCount` | `Count` | Total invocations per service and operation |

---

## 2. CloudWatch Alarms (`infrastructure/template.yaml`)

| Alarm Logical ID | Alarm Name | Namespace / Metric | Period & Evaluation | Threshold |
|---|---|---|---|---|
| `InventoryAHighLatencyAlarm` | `autorecover-inventory-a-high-latency` | `AutoRecover/Workload` · `OperationLatencyMs` (`p95`) | `10s`, `2 of 2` | `> 1500` ms |
| `InventoryAHighErrorRateAlarm` | `autorecover-inventory-a-high-error-rate` | `AutoRecover/Workload` · `OperationErrorCount` (`Sum`) | `10s`, `2 of 2` | `>= 5` |
| `InventoryAThrottlingAlarm` | `autorecover-inventory-a-throttling` | `AWS/Lambda` · `Throttles` (`Sum`) | `60s`, `1 of 1` | `>= 3` |
| `InventoryAErrorsAlarm` | `autorecover-inventory-a-errors` | `AWS/Lambda` · `Errors` (`Sum`) | `60s`, `1 of 1` | `>= 3` |
| `InventoryBHighErrorRateAlarm` | `autorecover-inventory-b-high-error-rate` | `AutoRecover/Workload` · `OperationErrorCount` (`Sum`) | `10s`, `2 of 2` | `>= 5` |

All alarms set `TreatMissingData: notBreaching` to prevent idle startup periods from triggering false incidents.

---

## 3. EventBridge Routing & Failure Handling

- **Rule:** `AlarmStateChangeRule` (`autorecover-alarm-state-change`)
- **Pattern:** Matches `source: ["aws.cloudwatch"]`, `detail-type: ["CloudWatch Alarm State Change"]`, `detail.alarmName: [{"prefix": "autorecover-"}]`, and `detail.state.value: ["ALARM", "OK", "INSUFFICIENT_DATA"]`.
- **Direct Target:** `RecoveryWorkerFunction` (`autorecover-recovery-worker`) authorized via `RecoveryWorkerEventBridgePermission` (`events.amazonaws.com`).
- **Retry & Dead-Letter Policy:**
  - `RetryPolicy`: `MaximumRetryAttempts: 2`, `MaximumEventAgeInSeconds: 300`.
  - `DeadLetterConfig`: Routes failed deliveries to SQS `MonitoringEventDLQ` (`autorecover-monitoring-event-dlq`, 14-day retention) permitted via `MonitoringEventDLQPolicy`.

---

## 4. Recovery Worker Event Ingestion & Deduplication (`control-plane/recovery_worker/`)

1. **Validation & Normalization (`event_normalizer.py`):**
   - Validates raw EventBridge envelope (`EventBridgeAlarmEvent`) and converts recognized alarms into `NormalisedIncidentEvent` (`docs/schemas.md` Section 5).
   - Malformed payloads return `INVALID_EVENT` without throwing retry loops; non-AutoRecover alarms return `IGNORED_UNSUPPORTED`.
2. **At-Least-Once Deduplication (`deduplication.py`):**
   - Uses DynamoDB `autorecover-event-dedup` (`PK: dedup_key`, `ttl` enabled) with conditional `PutItem` (`attribute_not_exists(dedup_key) OR #ttl < :now`).
   - Duplicate deliveries within the same `{root_service}:{failure_type}:{alarm_state}:{minute_bucket}` window return `DUPLICATE_IGNORED` without triggering duplicate orchestration.
3. **Orchestration Handoff (`handler.py`):**
   - Invokes a pluggable `processor(normalized_event)` callback so Issue #15 attaches dependency analysis, policy evaluation, and automated failover without rewriting event ingestion.
