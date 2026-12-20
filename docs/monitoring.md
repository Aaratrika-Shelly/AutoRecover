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
| `InventoryAHighErrorRateAlarm` | `autorecover-inventory-a-high-error-rate` | `AutoRecover/Workload` · Metric math `IF(requests >= 5, (errors / requests) * 100, 0)` | `10s`, `2 of 2` | `>= 20%` |
| `InventoryAThrottlingAlarm` | `autorecover-inventory-a-throttling` | `AWS/Lambda` · `Throttles` (`Sum`) | `60s`, `1 of 1` | `>= 3` |
| `InventoryAErrorsAlarm` | `autorecover-inventory-a-errors` | `AWS/Lambda` · `Errors` (`Sum`) | `60s`, `1 of 1` | `>= 3` |
| `InventoryBHighErrorRateAlarm` | `autorecover-inventory-b-high-error-rate` | `AutoRecover/Workload` · Metric math `IF(requests >= 5, (errors / requests) * 100, 0)` | `10s`, `2 of 2` | `>= 20%` |

All alarms set `TreatMissingData: notBreaching` to prevent idle startup periods from triggering false incidents. The metric-math error-rate alarms require at least 5 requests in the 10-second period before evaluating percentage error rate.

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
   - **`INSUFFICIENT_DATA` Handling:** Treated explicitly as a non-failure monitoring signal (`failure_type="UNKNOWN"`, `severity="LOW"`, `details.signal_classification="MONITORING_SIGNAL"`, `details.requires_failover_evaluation=False`) so it never independently triggers failover.
2. **Lease-Based At-Least-Once Deduplication (`deduplication.py`):**
   - Deduplication keys incorporate the stable EventBridge `event.id` (`{root_service}:{failure_type}:{alarm_state}:{event_id}`), deduplicating redeliveries of the same EventBridge event without suppressing rapid `ALARM -> OK -> ALARM` transitions within the same minute.
   - Acquires an `IN_PROGRESS` lease (`lease_owner`, `lease_expires_at`) before invoking downstream processing, transitions to `COMPLETED` only after processing succeeds, and marks `FAILED` (preserving retryability) if processing raises an error.
3. **Orchestration Handoff (`handler.py`):**
   - Invokes a pluggable `processor(normalized_event)` callback so Issue #15 attaches dependency analysis, policy evaluation, and automated failover without rewriting event ingestion.
