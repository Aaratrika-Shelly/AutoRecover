"use client";

import { useState } from "react";
import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";

import {
  useIncidentInspection,
  useIncidentsList,
  useManualRecoveryMutation,
} from "@/hooks/useIncidents";
import { ControlPlaneApiError } from "@/lib/api-client";
import {
  buildRecoveryLifecycleTimeline,
  classifyRecoveryOutcome,
  type LifecycleStageStatus,
} from "@/lib/incident-timeline";
import type {
  IncidentRecord,
  IncidentStatus,
  SeverityLevel,
} from "@/types/control-plane";

const STATUS_OPTIONS: readonly IncidentStatus[] = [
  "DETECTED",
  "DIAGNOSING",
  "RECOVERING",
  "VERIFYING",
  "RECOVERED",
  "RECOVERY_FAILED",
  "MANUAL_INTERVENTION_REQUIRED",
];

const SEVERITY_OPTIONS: readonly SeverityLevel[] = [
  "LOW",
  "MEDIUM",
  "HIGH",
  "CRITICAL",
];

function formatError(err: unknown): string {
  if (err instanceof ControlPlaneApiError) {
    return `${err.code}: ${err.message}`;
  }
  if (err instanceof Error) {
    return err.message;
  }
  return "Unable to load incident data.";
}

function statusPillClass(status: string): string {
  if (status === "RECOVERED") return "border-emerald-700/70 bg-emerald-950/60 text-emerald-300";
  if (status === "VERIFYING" || status === "RECOVERING") {
    return "border-sky-700/70 bg-sky-950/60 text-sky-300";
  }
  if (status === "RECOVERY_FAILED" || status === "MANUAL_INTERVENTION_REQUIRED") {
    return "border-red-700/70 bg-red-950/60 text-red-300";
  }
  return "border-amber-700/70 bg-amber-950/60 text-amber-300";
}

function stageBadgeClass(status: LifecycleStageStatus): string {
  if (status === "verified") return "border-emerald-600/80 bg-emerald-950/80 text-emerald-300";
  if (status === "completed") return "border-blue-700/70 bg-blue-950/60 text-blue-200";
  if (status === "in_progress") return "border-sky-600/80 bg-sky-950/80 text-sky-300";
  if (status === "suppressed") return "border-amber-700/80 bg-amber-950/70 text-amber-300";
  if (status === "failed") return "border-red-700/80 bg-red-950/80 text-red-300";
  return "border-slate-700 bg-slate-900 text-slate-400";
}

function StageIcon({ status }: { status: LifecycleStageStatus }) {
  if (status === "verified" || status === "completed") {
    return <CheckCircle2 size={15} className="text-emerald-400" />;
  }
  if (status === "in_progress") {
    return <Loader2 size={15} className="animate-spin text-sky-400" />;
  }
  if (status === "suppressed") {
    return <ShieldAlert size={15} className="text-amber-400" />;
  }
  if (status === "failed") {
    return <AlertOctagon size={15} className="text-red-400" />;
  }
  return <Clock size={15} className="text-slate-500" />;
}

export function IncidentTimelinePanel() {
  const [statusFilter, setStatusFilter] = useState<IncidentStatus | "">("");
  const [severityFilter, setSeverityFilter] = useState<SeverityLevel | "">("");
  const [serviceFilter, setServiceFilter] = useState<string>("");
  const [cursorStack, setCursorStack] = useState<string[]>([]);
  const [selectedIncidentId, setSelectedIncidentId] = useState<string | null>(null);

  const currentToken = cursorStack.length > 0 ? cursorStack[cursorStack.length - 1] : undefined;

  const listQuery = useIncidentsList({
    status: statusFilter || undefined,
    severity: severityFilter || undefined,
    root_service: serviceFilter.trim() || undefined,
    limit: 10,
    next_token: currentToken,
  });

  const incidents = listQuery.data?.incidents ?? [];
  const effectiveSelectedId =
    selectedIncidentId && incidents.some((i) => i.incident_id === selectedIncidentId)
      ? selectedIncidentId
      : (incidents[0]?.incident_id ?? null);

  const { detailQuery, actionsQuery } = useIncidentInspection(effectiveSelectedId);
  const manualRecovery = useManualRecoveryMutation();

  const detail = detailQuery.data;
  const actions = actionsQuery.data?.actions ?? [];
  const activeIncident: IncidentRecord | null = detail?.incident ?? null;
  const auditLogs = detail?.audit_logs ?? [];

  const lifecycleStages = activeIncident
    ? buildRecoveryLifecycleTimeline({
        incident: activeIncident,
        auditLogs,
        actions,
      })
    : [];

  const outcomeBadge = activeIncident
    ? classifyRecoveryOutcome({
        incident: activeIncident,
        actions,
        auditLogs,
      })
    : null;

  const canTriggerManualFailover =
    activeIncident !== null &&
    (activeIncident.root_service === "inventory-a" ||
      activeIncident.root_service === "inventory-b") &&
    !["RECOVERED", "RECOVERY_FAILED", "MANUAL_INTERVENTION_REQUIRED"].includes(
      activeIncident.status,
    );

  function handleFilterChange(resetFn: () => void) {
    setCursorStack([]);
    setSelectedIncidentId(null);
    resetFn();
  }

  function handleManualFailover(incident: IncidentRecord) {
    const targetService =
      incident.root_service === "inventory-a" ? "inventory-b" : "inventory-a";
    manualRecovery.mutate({
      incident_id: incident.incident_id,
      action_type: "INVENTORY_FAILOVER",
      target_service: targetService,
      idempotency_key: `${incident.incident_id}:manual:${Date.now()}`,
    });
  }

  return (
    <section id="incidents" className="panel overflow-hidden">
      <div className="panel-heading flex-wrap">
        <div>
          <h2 className="flex items-center gap-2">
            <AlertTriangle size={16} className="text-amber-400" />
            Incident List & Recovery Lifecycle
          </h2>
          <p className="muted mt-1 text-xs">
            Inspect backend-recorded incidents, blast radius, guardrail decisions, and verification outcomes.
          </p>
        </div>

        <span className="status">
          <RefreshCw
            size={12}
            className={listQuery.isFetching ? "animate-spin text-blue-400" : "text-slate-400"}
          />
          2s Polling
        </span>
      </div>

      {/* Filters */}
      <div className="grid grid-cols-1 gap-2.5 border-b border-slate-800/80 px-5 py-3 sm:grid-cols-3">
        <select
          aria-label="Filter by incident status"
          value={statusFilter}
          onChange={(e) =>
            handleFilterChange(() => setStatusFilter(e.target.value as IncidentStatus | ""))
          }
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100"
        >
          <option value="">All Statuses</option>
          {STATUS_OPTIONS.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter by severity"
          value={severityFilter}
          onChange={(e) =>
            handleFilterChange(() => setSeverityFilter(e.target.value as SeverityLevel | ""))
          }
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100"
        >
          <option value="">All Severities</option>
          {SEVERITY_OPTIONS.map((sev) => (
            <option key={sev} value={sev}>
              {sev}
            </option>
          ))}
        </select>

        <input
          aria-label="Filter by service"
          type="text"
          placeholder="Service filter (e.g. inventory-a)"
          value={serviceFilter}
          onChange={(e) => handleFilterChange(() => setServiceFilter(e.target.value))}
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-500"
        />
      </div>

      {listQuery.error ? (
        <div
          role="alert"
          className="m-5 flex items-start gap-2 rounded-lg border border-red-800/70 bg-red-950/40 px-3.5 py-2.5 text-xs text-red-200"
        >
          <AlertTriangle size={15} className="mt-0.5 shrink-0 text-red-400" />
          <span>{formatError(listQuery.error)}</span>
        </div>
      ) : null}

      <div className="grid grid-cols-1 divide-y divide-slate-800 lg:grid-cols-[0.95fr_1.25fr] lg:divide-x lg:divide-y-0">
        {/* Incident List */}
        <div className="flex flex-col">
          <div className="max-h-[470px] divide-y divide-slate-800/80 overflow-y-auto">
            {listQuery.isLoading ? (
              <div className="flex items-center justify-center gap-2 p-10 text-xs text-slate-400">
                <Loader2 size={16} className="animate-spin text-blue-400" />
                Loading incidents...
              </div>
            ) : incidents.length === 0 ? (
              <div className="p-8 text-center">
                <p className="text-sm font-medium text-slate-300">No incidents recorded</p>
                <p className="muted mt-1 text-xs">
                  Trigger a flash-sale fault scenario or wait for CloudWatch alarms to fire.
                </p>
              </div>
            ) : (
              incidents.map((inc) => {
                const selected = inc.incident_id === effectiveSelectedId;
                return (
                  <button
                    key={inc.incident_id}
                    type="button"
                    onClick={() => setSelectedIncidentId(inc.incident_id)}
                    className={`w-full cursor-pointer px-4 py-3 text-left transition ${
                      selected
                        ? "bg-blue-950/40 border-l-2 border-l-blue-500"
                        : "hover:bg-slate-900/70"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-semibold text-slate-200">
                        {inc.incident_id}
                      </span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${statusPillClass(
                          inc.status,
                        )}`}
                      >
                        {inc.status}
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-300">
                      <span className="font-medium">{inc.root_service}</span>
                      <span className="text-slate-500">·</span>
                      <span>{inc.failure_type}</span>
                      <span className="text-slate-500">·</span>
                      <span className="text-amber-300">{inc.severity}</span>
                    </div>
                    <div className="muted mt-1 text-[11px]">{inc.detected_at}</div>
                  </button>
                );
              })
            )}
          </div>

          <div className="mt-auto flex items-center justify-between border-t border-slate-800 px-4 py-2.5 text-xs">
            <button
              type="button"
              disabled={cursorStack.length === 0}
              onClick={() => setCursorStack((prev) => prev.slice(0, -1))}
              className="inline-flex items-center gap-1 rounded border border-slate-700 px-2.5 py-1 text-slate-300 disabled:opacity-40"
            >
              <ChevronLeft size={13} /> Prev
            </button>
            <span className="muted text-[11px]">Page {cursorStack.length + 1}</span>
            <button
              type="button"
              disabled={!listQuery.data?.next_token}
              onClick={() => {
                const next = listQuery.data?.next_token;
                if (next) {
                  setCursorStack((prev) => [...prev, next]);
                }
              }}
              className="inline-flex items-center gap-1 rounded border border-slate-700 px-2.5 py-1 text-slate-300 disabled:opacity-40"
            >
              Next <ChevronRight size={13} />
            </button>
          </div>
        </div>

        {/* Selected Incident Detail & 5-Stage Lifecycle Timeline */}
        <div className="p-5">
          {!effectiveSelectedId ? (
            <div className="flex h-full min-h-[260px] items-center justify-center text-xs text-slate-400">
              Select an incident to inspect its blast radius, recovery decisions, and timeline.
            </div>
          ) : detailQuery.isLoading ? (
            <div className="flex min-h-[260px] items-center justify-center gap-2 text-xs text-slate-400">
              <Loader2 size={16} className="animate-spin text-blue-400" />
              Loading incident lifecycle...
            </div>
          ) : detailQuery.error ? (
            <div className="rounded-lg border border-red-800/70 bg-red-950/40 p-3 text-xs text-red-200">
              {formatError(detailQuery.error)}
            </div>
          ) : activeIncident ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-sm font-semibold text-slate-100">
                      {activeIncident.incident_id}
                    </span>
                    {outcomeBadge ? (
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                          outcomeBadge.tone === "verified"
                            ? "border-emerald-600/80 bg-emerald-950/70 text-emerald-300"
                            : outcomeBadge.tone === "suppressed"
                              ? "border-amber-600/80 bg-amber-950/70 text-amber-300"
                              : outcomeBadge.tone === "failed"
                                ? "border-red-600/80 bg-red-950/70 text-red-300"
                                : "border-sky-600/80 bg-sky-950/70 text-sky-300"
                        }`}
                      >
                        {outcomeBadge.label}
                      </span>
                    ) : null}
                  </div>
                  <p className="muted mt-1 text-xs">
                    Blast Radius:{" "}
                    <span className="text-slate-200">
                      {activeIncident.blast_radius.length > 0
                        ? activeIncident.blast_radius.join(", ")
                        : "None reported"}
                    </span>{" "}
                    · Retries: <span className="text-slate-200">{activeIncident.retry_count}</span>
                  </p>
                </div>

                {canTriggerManualFailover ? (
                  <button
                    type="button"
                    disabled={manualRecovery.isPending}
                    onClick={() => handleManualFailover(activeIncident)}
                    className="action-button secondary cursor-pointer text-xs"
                  >
                    <ShieldCheck size={14} />
                    {manualRecovery.isPending ? "Requesting..." : "Guarded Manual Failover"}
                  </button>
                ) : null}
              </div>

              {manualRecovery.error ? (
                <div className="rounded-lg border border-amber-700/70 bg-amber-950/40 px-3 py-2 text-xs text-amber-200">
                  Guardrail response: {formatError(manualRecovery.error)}
                </div>
              ) : null}

              {/* 5-Stage Lifecycle Timeline */}
              <div className="space-y-2.5">
                {lifecycleStages.map((stage, idx) => (
                  <div
                    key={stage.key}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 px-3.5 py-2.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2 text-xs font-semibold text-slate-200">
                        <StageIcon status={stage.status} />
                        <span>
                          {idx + 1}. {stage.title}
                        </span>
                      </div>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${stageBadgeClass(
                          stage.status,
                        )}`}
                      >
                        {stage.outcomeLabel}
                      </span>
                    </div>
                    <p className="muted mt-1 text-xs">{stage.detail}</p>
                    {stage.timestamp ? (
                      <div className="mt-1 font-mono text-[10px] text-slate-500">
                        {stage.timestamp}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>

              {/* Action Attempts & Suppressed Decisions */}
              {actions.length > 0 ? (
                <div className="rounded-lg border border-slate-800 bg-slate-950/50 p-3">
                  <div className="mb-2 text-xs font-semibold text-slate-200">
                    Recovery Actions & Policy Decisions ({actions.length})
                  </div>
                  <div className="space-y-2">
                    {actions.map((act) => (
                      <div
                        key={act.action_id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-800/80 px-2.5 py-1.5 text-xs"
                      >
                        <div>
                          <span className="font-mono text-slate-200">{act.action_id}</span>{" "}
                          <span className="text-slate-400">
                            · {act.action_type} → {act.target_service} (attempt #{act.attempt_number})
                          </span>
                          {act.suppression_reason ? (
                            <div className="text-[11px] text-amber-300">
                              Suppressed: {act.suppression_reason}
                            </div>
                          ) : null}
                        </div>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                            act.status === "SUCCEEDED"
                              ? "border-emerald-700/70 bg-emerald-950/60 text-emerald-300"
                              : act.status === "REJECTED"
                                ? "border-amber-700/70 bg-amber-950/60 text-amber-300"
                                : act.status === "FAILED"
                                  ? "border-red-700/70 bg-red-950/60 text-red-300"
                                  : "border-sky-700/70 bg-sky-950/60 text-sky-300"
                          }`}
                        >
                          {act.status}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>
    </section>
  );
}
