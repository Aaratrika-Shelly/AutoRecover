"use client";

import { useMemo, useState } from "react";
import { Activity, AlertTriangle, Loader2, RefreshCw } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { useMetrics } from "@/hooks/useMetrics";
import { ControlPlaneApiError } from "@/lib/api-client";
import {
  buildMetricsComparison,
  formatOptionalMetric,
  formatOptionalPercent,
} from "@/lib/metrics-utils";
import type { EvaluationMode } from "@/types/control-plane";

function formatError(err: unknown): string {
  if (err instanceof ControlPlaneApiError) {
    return `${err.code}: ${err.message}`;
  }
  if (err instanceof Error) {
    return err.message;
  }
  return "Unable to load metrics.";
}

export function MetricsVisualizationPanel() {
  const [modeFilter, setModeFilter] = useState<EvaluationMode | undefined>(undefined);
  const metricsQuery = useMetrics(modeFilter);

  const runs = useMemo(
    () => metricsQuery.data?.runs ?? [],
    [metricsQuery.data?.runs],
  );
  const summary = useMemo(() => buildMetricsComparison(runs), [runs]);

  const hasComparisonData = Boolean(summary.baseline || summary.autorecover);

  return (
    <section id="metrics" className="panel overflow-hidden">
      <div className="panel-heading flex-wrap">
        <div>
          <h2 className="flex items-center gap-2">
            <Activity size={16} className="text-emerald-400" />
            Workload & Recovery Metrics
          </h2>
          <p className="muted mt-1 text-xs">
            Measured evaluation telemetry comparing Baseline vs. AutoRecover execution.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter metrics by mode"
            value={modeFilter ?? ""}
            onChange={(e) =>
              setModeFilter(
                e.target.value ? (e.target.value as EvaluationMode) : undefined,
              )
            }
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-100"
          >
            <option value="">All Modes</option>
            <option value="BASELINE">BASELINE</option>
            <option value="AUTORECOVER">AUTORECOVER</option>
          </select>

          <span className="status">
            <RefreshCw
              size={12}
              className={metricsQuery.isFetching ? "animate-spin text-blue-400" : "text-slate-400"}
            />
            2s Polling
          </span>
        </div>
      </div>

      {metricsQuery.error ? (
        <div
          role="alert"
          className="m-5 flex items-start gap-2 rounded-lg border border-red-800/70 bg-red-950/40 px-3.5 py-2.5 text-xs text-red-200"
        >
          <AlertTriangle size={15} className="mt-0.5 shrink-0 text-red-400" />
          <span>{formatError(metricsQuery.error)}</span>
        </div>
      ) : null}

      <div className="space-y-5 p-5">
        {metricsQuery.isLoading ? (
          <div className="flex min-h-[260px] items-center justify-center gap-2 text-xs text-slate-400">
            <Loader2 size={16} className="animate-spin text-blue-400" />
            Loading evaluation metrics...
          </div>
        ) : !hasComparisonData ? (
          <div className="flex min-h-[240px] flex-col items-center justify-center rounded-xl border border-dashed border-slate-800 p-8 text-center">
            <p className="text-sm font-medium text-slate-300">No backend evaluation metrics yet</p>
            <p className="muted mt-1 max-w-md text-xs">
              Run a Baseline or AutoRecover flash-sale evaluation to populate measured success rates,
              latency percentiles, MTTD, and MTTR.
            </p>
          </div>
        ) : (
          <>
            {/* KPI Measurement Summary (strictly from backend fields, N/A if absent) */}
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5">
                <div className="muted text-[11px]">Fault-to-Detection (MTTD)</div>
                <div className="mt-1 text-lg font-semibold text-slate-100">
                  {formatOptionalMetric(summary.autorecover?.mttd_seconds, "s")}
                </div>
                <div className="muted mt-0.5 text-[10px]">
                  {summary.autorecover ? `Run ${summary.autorecover.run_id}` : "No AutoRecover run"}
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5">
                <div className="muted text-[11px]">Mean Time to Recover (MTTR)</div>
                <div className="mt-1 text-lg font-semibold text-emerald-300">
                  {formatOptionalMetric(summary.autorecover?.mttr_seconds, "s")}
                </div>
                <div className="muted mt-0.5 text-[10px]">
                  Baseline: {formatOptionalMetric(summary.baseline?.mttr_seconds, "s")}
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5">
                <div className="muted text-[11px]">Checkout Success Rate</div>
                <div className="mt-1 text-lg font-semibold text-blue-300">
                  {formatOptionalPercent(summary.autorecover?.checkout_success_rate)}
                </div>
                <div className="muted mt-0.5 text-[10px]">
                  Baseline: {formatOptionalPercent(summary.baseline?.checkout_success_rate)}
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5">
                <div className="muted text-[11px]">Failed Orders</div>
                <div className="mt-1 text-lg font-semibold text-slate-100">
                  {formatOptionalMetric(summary.autorecover?.failed_orders, "", 0)}
                </div>
                <div className="muted mt-0.5 text-[10px]">
                  Baseline: {formatOptionalMetric(summary.baseline?.failed_orders, "", 0)}
                </div>
              </div>
            </div>

            {/* Recharts Baseline vs AutoRecover Visualizations */}
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-4">
                <div className="mb-2 text-xs font-semibold text-slate-200">
                  Reliability Comparison (%)
                </div>
                <div className="h-[220px] w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={summary.rateComparison}>
                      <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
                      <XAxis dataKey="metric" stroke="#94a3b8" fontSize={11} />
                      <YAxis domain={[0, 100]} stroke="#94a3b8" fontSize={11} unit="%" />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: "#0f172a",
                          borderColor: "#334155",
                          fontSize: "12px",
                        }}
                        formatter={(value: unknown) =>
                          value === null || value === undefined ? "N/A" : `${value}%`
                        }
                      />
                      <Legend wrapperStyle={{ fontSize: "11px" }} />
                      <Bar dataKey="baseline" name="Baseline" fill="#f59e0b" radius={[4, 4, 0, 0]} />
                      <Bar dataKey="autorecover" name="AutoRecover" fill="#10b981" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-4">
                <div className="mb-2 text-xs font-semibold text-slate-200">
                  Latency Comparison (ms)
                </div>
                <div className="h-[220px] w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={summary.latencyComparison}>
                      <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
                      <XAxis dataKey="metric" stroke="#94a3b8" fontSize={11} />
                      <YAxis stroke="#94a3b8" fontSize={11} unit="ms" />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: "#0f172a",
                          borderColor: "#334155",
                          fontSize: "12px",
                        }}
                        formatter={(value: unknown) =>
                          value === null || value === undefined ? "N/A" : `${value} ms`
                        }
                      />
                      <Legend wrapperStyle={{ fontSize: "11px" }} />
                      <Bar dataKey="baseline" name="Baseline" fill="#f59e0b" radius={[4, 4, 0, 0]} />
                      <Bar dataKey="autorecover" name="AutoRecover" fill="#38bdf8" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </div>

            {/* Evaluation Runs Table with Measurement Period & Scenario Metadata */}
            <div className="overflow-x-auto rounded-xl border border-slate-800">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 bg-slate-950/80 text-[11px] text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Run ID</th>
                    <th className="px-3 py-2">Mode</th>
                    <th className="px-3 py-2">Scenario</th>
                    <th className="px-3 py-2">Window (UTC)</th>
                    <th className="px-3 py-2">Success</th>
                    <th className="px-3 py-2">p95</th>
                    <th className="px-3 py-2">MTTR</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/80">
                  {runs.map((run) => (
                    <tr key={run.run_id} className="hover:bg-slate-900/40">
                      <td className="px-3 py-2 font-mono text-slate-200">{run.run_id}</td>
                      <td className="px-3 py-2">
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                            run.mode === "AUTORECOVER"
                              ? "border-emerald-700/70 bg-emerald-950/60 text-emerald-300"
                              : "border-amber-700/70 bg-amber-950/60 text-amber-300"
                          }`}
                        >
                          {run.mode}
                        </span>
                      </td>
                      <td className="px-3 py-2 text-slate-300">
                        {String(run.fault_scenario?.fault_type ?? "—")} on{" "}
                        {String(run.fault_scenario?.target_service ?? "—")}
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] text-slate-400">
                        {run.started_at}
                      </td>
                      <td className="px-3 py-2 text-slate-200">
                        {formatOptionalPercent(run.checkout_success_rate)}
                      </td>
                      <td className="px-3 py-2 text-slate-200">
                        {formatOptionalMetric(run.p95_latency_ms, "ms")}
                      </td>
                      <td className="px-3 py-2 text-slate-200">
                        {formatOptionalMetric(run.mttr_seconds, "s")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
