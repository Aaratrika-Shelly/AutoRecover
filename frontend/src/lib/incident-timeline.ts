import type {
  AuditLogRecord,
  IncidentRecord,
  RecoveryActionRecord,
} from "../types/control-plane";

export type LifecycleStageStatus =
  | "completed"
  | "verified"
  | "in_progress"
  | "suppressed"
  | "failed"
  | "pending";

export interface LifecycleStageItem {
  key:
    | "detection"
    | "blast_radius"
    | "policy_evaluation"
    | "recovery_execution"
    | "verification";
  title: string;
  status: LifecycleStageStatus;
  outcomeLabel: string;
  timestamp: string | null;
  detail: string;
}

export function classifyRecoveryOutcome(options: {
  incident: IncidentRecord;
  actions: RecoveryActionRecord[];
  auditLogs: AuditLogRecord[];
}): {
  label: string;
  tone: "verified" | "completed_unverified" | "in_progress" | "suppressed" | "failed";
} {
  const { incident, actions, auditLogs } = options;
  const verificationLog = [...auditLogs]
    .reverse()
    .find((log) => log.operation === "POST_RECOVERY_VERIFICATION");

  if (incident.status === "RECOVERED" && verificationLog?.outcome === "SUCCEEDED") {
    return { label: "Recovery Verified", tone: "verified" };
  }

  const hasSuppressed = actions.some((a) => a.status === "REJECTED");
  const hasExecutedOrAttempted = actions.some((a) => a.attempt_number >= 1);
  if (
    incident.status === "MANUAL_INTERVENTION_REQUIRED" &&
    hasSuppressed &&
    !hasExecutedOrAttempted
  ) {
    return { label: "Suppressed by Guardrails", tone: "suppressed" };
  }

  if (
    incident.status === "RECOVERY_FAILED" ||
    incident.status === "MANUAL_INTERVENTION_REQUIRED"
  ) {
    return { label: "Recovery Failed / Escalated", tone: "failed" };
  }

  const hasSucceededAction = actions.some((a) => a.status === "SUCCEEDED");
  if (incident.status === "VERIFYING" && hasSucceededAction) {
    return {
      label: "Action Completed · Verification Pending",
      tone: "completed_unverified",
    };
  }

  return { label: `Recovery Initiated (${incident.status})`, tone: "in_progress" };
}

export function buildRecoveryLifecycleTimeline(options: {
  incident: IncidentRecord;
  auditLogs: AuditLogRecord[];
  actions: RecoveryActionRecord[];
}): LifecycleStageItem[] {
  const { incident, auditLogs, actions } = options;
  const findLatestLog = (op: string) =>
    [...auditLogs].reverse().find((log) => log.operation === op) ?? null;

  const detectedLog = findLatestLog("INCIDENT_DETECTED");
  const blastLog = findLatestLog("BLAST_RADIUS_ANALYZED");
  const policyLog = findLatestLog("RECOVERY_POLICY_EVALUATED");
  const routingLog = findLatestLog("UPDATE_INVENTORY_ROUTING");
  const executionStartedLog = findLatestLog("RECOVERY_EXECUTION_STARTED");
  const standbyFailLog = auditLogs.find(
    (log) => log.operation === "STANDBY_HEALTH_CHECK" && log.outcome === "FAILED",
  );
  const verificationLog = findLatestLog("POST_RECOVERY_VERIFICATION");

  const executedActions = actions.filter((a) => a.attempt_number >= 1);
  const suppressedActions = actions.filter((a) => a.status === "REJECTED");
  const latestAttempt = executedActions[0] ?? null;
  const latestSuppressed = suppressedActions[0] ?? null;

  // 1. Detection
  const detectionStage: LifecycleStageItem = {
    key: "detection",
    title: "Incident Detection",
    status: "completed",
    outcomeLabel: `${incident.severity} · ${incident.failure_type}`,
    timestamp: detectedLog?.occurred_at ?? incident.detected_at,
    detail:
      incident.summary ??
      `Detected ${incident.failure_type} on ${incident.root_service}.`,
  };

  // 2. Blast Radius Analysis
  const blastAnalyzed = Boolean(blastLog) || incident.blast_radius.length > 0 || incident.status !== "DETECTED";
  const blastStage: LifecycleStageItem = {
    key: "blast_radius",
    title: "Dependency & Blast-Radius Analysis",
    status: blastAnalyzed ? "completed" : "pending",
    outcomeLabel: blastAnalyzed
      ? incident.blast_radius.length > 0
        ? `${incident.blast_radius.length} impacted upstream`
        : "No upstream impact"
      : "Pending",
    timestamp: blastLog?.occurred_at ?? null,
    detail: blastAnalyzed
      ? incident.blast_radius.length > 0
        ? `Impacted services: ${incident.blast_radius.join(", ")}`
        : "Isolated failure without synchronous upstream impact."
      : "Awaiting dependency graph analysis.",
  };

  // 3. Recovery Policy Evaluation
  let policyStatus: LifecycleStageStatus = "pending";
  let policyOutcomeLabel = "Pending";
  let policyDetail = "Awaiting policy evaluation.";
  if (policyLog?.outcome === "SUPPRESSED" || (!latestAttempt && latestSuppressed)) {
    policyStatus = "suppressed";
    const reason =
      String(policyLog?.details?.suppression_reason ?? latestSuppressed?.suppression_reason ?? "SUPPRESSED");
    policyOutcomeLabel = reason;
    policyDetail =
      String(policyLog?.details?.reason ?? latestSuppressed?.message ?? "Recovery suppressed by policy guardrails.");
  } else if (policyLog?.outcome === "EXECUTABLE" || latestAttempt) {
    policyStatus = "completed";
    policyOutcomeLabel = `Authorized (${latestAttempt?.action_type ?? String(policyLog?.details?.action_type ?? "POLICY")})`;
    policyDetail = `Target: ${latestAttempt?.target_service ?? String(policyLog?.details?.target_service ?? "-")}`;
  }

  const policyStage: LifecycleStageItem = {
    key: "policy_evaluation",
    title: "Recovery Policy Evaluation",
    status: policyStatus,
    outcomeLabel: policyOutcomeLabel,
    timestamp: policyLog?.occurred_at ?? latestSuppressed?.requested_at ?? latestAttempt?.requested_at ?? null,
    detail: policyDetail,
  };

  // 4. Recovery Execution
  let execStatus: LifecycleStageStatus = "pending";
  let execOutcomeLabel = "Not Executed";
  let execTimestamp: string | null = null;
  let execDetail = "No execution attempt recorded.";

  if (policyStatus === "suppressed") {
    execStatus = "suppressed";
    execOutcomeLabel = "Skipped (Suppressed)";
    execDetail = "Execution skipped because policy guardrails suppressed recovery.";
  } else if (latestAttempt) {
    execTimestamp = latestAttempt.completed_at ?? latestAttempt.started_at ?? routingLog?.occurred_at ?? executionStartedLog?.occurred_at ?? null;
    if (latestAttempt.status === "SUCCEEDED") {
      execStatus = "completed";
      execOutcomeLabel = `Action Completed (Attempt #${latestAttempt.attempt_number})`;
      execDetail = latestAttempt.message || `Executed ${latestAttempt.action_type} on ${latestAttempt.target_service}.`;
    } else if (latestAttempt.status === "FAILED") {
      execStatus = "failed";
      execOutcomeLabel = `Execution Failed (Attempt #${latestAttempt.attempt_number})`;
      execDetail = latestAttempt.message || standbyFailLog?.details?.reason?.toString() || "Recovery execution failed.";
    } else {
      execStatus = "in_progress";
      execOutcomeLabel = `Recovery Initiated (${latestAttempt.status})`;
      execDetail = latestAttempt.message || `Executing ${latestAttempt.action_type}...`;
    }
  }

  const executionStage: LifecycleStageItem = {
    key: "recovery_execution",
    title: "Recovery Execution",
    status: execStatus,
    outcomeLabel: execOutcomeLabel,
    timestamp: execTimestamp,
    detail: execDetail,
  };

  // 5. Post-Recovery Verification
  let verifyStatus: LifecycleStageStatus = "pending";
  let verifyOutcomeLabel = "Awaiting Verification";
  let verifyDetail = "Post-recovery checkout verification has not completed.";

  if (policyStatus === "suppressed" || execStatus === "failed") {
    verifyStatus = policyStatus === "suppressed" ? "suppressed" : "failed";
    verifyOutcomeLabel = policyStatus === "suppressed" ? "Not Run (Suppressed)" : "Not Verified";
    verifyDetail =
      policyStatus === "suppressed"
        ? "Verification skipped because recovery was suppressed."
        : "Verification skipped due to execution failure.";
  } else if (verificationLog) {
    if (verificationLog.outcome === "SUCCEEDED" && incident.status === "RECOVERED") {
      verifyStatus = "verified";
      verifyOutcomeLabel = "Successfully Verified";
      const orderId = verificationLog.details?.order_id;
      const durationMs = verificationLog.details?.duration_ms;
      verifyDetail = `Checkout verification passed${orderId ? ` (order ${String(orderId)})` : ""}${durationMs !== undefined ? ` in ${String(durationMs)}ms` : ""}.`;
    } else {
      verifyStatus = "failed";
      verifyOutcomeLabel = "Verification Failed";
      verifyDetail =
        String(verificationLog.details?.reason ?? "Post-recovery checkout verification failed.");
    }
  } else if (incident.status === "VERIFYING") {
    verifyStatus = "in_progress";
    verifyOutcomeLabel = "Verifying Checkout Path";
    verifyDetail = "Routing updated; awaiting checkout-path verification result.";
  }

  const verificationStage: LifecycleStageItem = {
    key: "verification",
    title: "Post-Recovery Verification",
    status: verifyStatus,
    outcomeLabel: verifyOutcomeLabel,
    timestamp: verificationLog?.occurred_at ?? incident.resolved_at ?? null,
    detail: verifyDetail,
  };

  return [
    detectionStage,
    blastStage,
    policyStage,
    executionStage,
    verificationStage,
  ];
}
