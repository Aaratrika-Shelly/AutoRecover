import assert from "node:assert/strict";
import test from "node:test";

import {
  buildRecoveryLifecycleTimeline,
  classifyRecoveryOutcome,
} from "../incident-timeline";
import {
  buildMetricsComparison,
  formatOptionalMetric,
  formatOptionalPercent,
} from "../metrics-utils";
import type {
  AuditLogRecord,
  EvaluationRunRecord,
  IncidentRecord,
  RecoveryActionRecord,
} from "../../types/control-plane";

function baseIncident(status: IncidentRecord["status"]): IncidentRecord {
  return {
    incident_id: "inc-test-1",
    root_service: "inventory-a",
    failure_type: "HIGH_LATENCY",
    severity: "HIGH",
    status,
    blast_radius: ["inventory-router", "order-service"],
    recovery_action_id: "act-1",
    retry_count: 1,
    detected_at: "2026-12-20T09:00:00Z",
    updated_at: "2026-12-20T09:01:00Z",
    resolved_at: status === "RECOVERED" ? "2026-12-20T09:01:05Z" : null,
  };
}

test("timeline distinguishes verified recovery from completed-but-unverified routing update", () => {
  const unverifiedIncident = baseIncident("VERIFYING");
  const actionSucceeded: RecoveryActionRecord = {
    action_id: "act-1",
    incident_id: "inc-test-1",
    action_type: "INVENTORY_FAILOVER",
    target_service: "inventory-b",
    status: "SUCCEEDED",
    attempt_number: 1,
    idempotency_key: "k1",
    requested_at: "2026-12-20T09:00:30Z",
    message: "Routing flipped",
  };
  const routingOnlyLogs: AuditLogRecord[] = [
    {
      audit_id: "a1",
      incident_id: "inc-test-1",
      actor: "recovery-worker",
      operation: "INCIDENT_DETECTED",
      occurred_at: "2026-12-20T09:00:00Z",
      outcome: "SUCCEEDED",
      details: {},
    },
    {
      audit_id: "a2",
      incident_id: "inc-test-1",
      actor: "recovery-worker",
      operation: "UPDATE_INVENTORY_ROUTING",
      occurred_at: "2026-12-20T09:00:35Z",
      outcome: "SUCCEEDED",
      details: { new_active_inventory: "inventory-b" },
    },
  ];

  const unverifiedOutcome = classifyRecoveryOutcome({
    incident: unverifiedIncident,
    actions: [actionSucceeded],
    auditLogs: routingOnlyLogs,
  });
  assert.equal(unverifiedOutcome.tone, "completed_unverified");

  const unverifiedStages = buildRecoveryLifecycleTimeline({
    incident: unverifiedIncident,
    actions: [actionSucceeded],
    auditLogs: routingOnlyLogs,
  });
  assert.equal(unverifiedStages[3].status, "completed");
  assert.equal(unverifiedStages[4].status, "in_progress");

  const verifiedIncident = baseIncident("RECOVERED");
  const verifiedLogs: AuditLogRecord[] = [
    ...routingOnlyLogs,
    {
      audit_id: "a3",
      incident_id: "inc-test-1",
      actor: "recovery-worker",
      operation: "POST_RECOVERY_VERIFICATION",
      occurred_at: "2026-12-20T09:01:05Z",
      outcome: "SUCCEEDED",
      details: { order_id: "order-v1", duration_ms: 120 },
    },
  ];
  const verifiedOutcome = classifyRecoveryOutcome({
    incident: verifiedIncident,
    actions: [actionSucceeded],
    auditLogs: verifiedLogs,
  });
  assert.equal(verifiedOutcome.tone, "verified");
  const verifiedStages = buildRecoveryLifecycleTimeline({
    incident: verifiedIncident,
    actions: [actionSucceeded],
    auditLogs: verifiedLogs,
  });
  assert.equal(verifiedStages[4].status, "verified");
});

test("timeline renders suppressed guardrail decisions and failed execution accurately", () => {
  const suppressedIncident = {
    ...baseIncident("MANUAL_INTERVENTION_REQUIRED"),
    retry_count: 0,
  };
  const rejectedAction: RecoveryActionRecord = {
    action_id: "sup-1",
    incident_id: "inc-test-1",
    action_type: "INVENTORY_FAILOVER",
    target_service: "inventory-b",
    status: "REJECTED",
    attempt_number: 0,
    idempotency_key: "sup-key",
    requested_at: "2026-12-20T09:00:10Z",
    message: "Cooldown active",
    suppression_reason: "ACTION_SKIPPED_COOLDOWN",
  };
  const suppressedLogs: AuditLogRecord[] = [
    {
      audit_id: "a1",
      incident_id: "inc-test-1",
      actor: "recovery-worker",
      operation: "RECOVERY_POLICY_EVALUATED",
      occurred_at: "2026-12-20T09:00:10Z",
      outcome: "SUPPRESSED",
      details: { suppression_reason: "ACTION_SKIPPED_COOLDOWN", reason: "Cooldown active" },
    },
  ];

  const suppressedOutcome = classifyRecoveryOutcome({
    incident: suppressedIncident,
    actions: [rejectedAction],
    auditLogs: suppressedLogs,
  });
  assert.equal(suppressedOutcome.tone, "suppressed");

  const suppressedStages = buildRecoveryLifecycleTimeline({
    incident: suppressedIncident,
    actions: [rejectedAction],
    auditLogs: suppressedLogs,
  });
  assert.equal(suppressedStages[2].status, "suppressed");
  assert.equal(suppressedStages[3].status, "suppressed");
  assert.equal(suppressedStages[4].status, "suppressed");

  const failedAction: RecoveryActionRecord = {
    ...rejectedAction,
    action_id: "act-fail",
    status: "FAILED",
    attempt_number: 1,
    suppression_reason: null,
    message: "Standby unhealthy",
  };
  const failedStages = buildRecoveryLifecycleTimeline({
    incident: baseIncident("MANUAL_INTERVENTION_REQUIRED"),
    actions: [failedAction],
    auditLogs: [],
  });
  assert.equal(failedStages[3].status, "failed");
  assert.equal(failedStages[4].status, "failed");
});

test("metrics builder compares baseline vs autorecover and handles missing/empty data without fabricating numbers", () => {
  const empty = buildMetricsComparison([]);
  assert.equal(empty.baseline, null);
  assert.equal(empty.autorecover, null);
  assert.equal(empty.rateComparison[0].baseline, null);

  const partialRun: EvaluationRunRecord = {
    run_id: "run-b1",
    mode: "BASELINE",
    started_at: "2026-12-20T08:00:00Z",
    traffic_profile: {},
    fault_scenario: {},
    checkout_success_rate: 0.45,
    p50_latency_ms: 910,
    p95_latency_ms: null,
  };
  const autoRun: EvaluationRunRecord = {
    run_id: "run-a1",
    mode: "AUTORECOVER",
    started_at: "2026-12-20T09:00:00Z",
    traffic_profile: {},
    fault_scenario: {},
    checkout_success_rate: 0.98,
    service_availability: 0.99,
    recovery_success_rate: 1.0,
    mttd_seconds: 4.2,
    mttr_seconds: 11.8,
    p50_latency_ms: 140,
    p95_latency_ms: 380,
    failed_orders: 4,
  };

  const summary = buildMetricsComparison([partialRun, autoRun]);
  assert.equal(summary.baseline?.run_id, "run-b1");
  assert.equal(summary.autorecover?.run_id, "run-a1");
  assert.equal(summary.rateComparison[0].baseline, 45);
  assert.equal(summary.rateComparison[0].autorecover, 98);
  assert.equal(summary.latencyComparison[1].baseline, null);
  assert.equal(summary.latencyComparison[1].autorecover, 380);
  assert.equal(formatOptionalMetric(null, "ms"), "N/A");
  assert.equal(formatOptionalPercent(undefined), "N/A");
});
