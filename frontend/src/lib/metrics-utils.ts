import type { EvaluationRunRecord } from "../types/control-plane";

export interface ComparisonChartPoint {
  metric: string;
  baseline: number | null;
  autorecover: number | null;
  unit: string;
}

export interface RunLatencyPoint {
  runLabel: string;
  mode: string;
  p50Ms: number | null;
  p95Ms: number | null;
  successRatePct: number | null;
}

export interface BaselineVsAutoRecoverSummary {
  baseline: EvaluationRunRecord | null;
  autorecover: EvaluationRunRecord | null;
  rateComparison: ComparisonChartPoint[];
  latencyComparison: ComparisonChartPoint[];
  runSeries: RunLatencyPoint[];
}

function toPercent(value?: number | null): number | null {
  if (typeof value !== "number" || Number.isNaN(value)) {
    return null;
  }
  return Math.round(value * 1000) / 10;
}

function toRounded(value?: number | null, digits = 1): number | null {
  if (typeof value !== "number" || Number.isNaN(value)) {
    return null;
  }
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

export function formatOptionalMetric(
  value: number | null | undefined,
  suffix = "",
  digits = 1,
): string {
  if (typeof value !== "number" || Number.isNaN(value)) {
    return "N/A";
  }
  const rounded = toRounded(value, digits);
  return `${rounded}${suffix}`;
}

export function formatOptionalPercent(value: number | null | undefined): string {
  const pct = toPercent(value);
  if (pct === null) {
    return "N/A";
  }
  return `${pct}%`;
}

export function buildMetricsComparison(
  runs: EvaluationRunRecord[],
): BaselineVsAutoRecoverSummary {
  const sorted = [...runs].sort((a, b) => b.started_at.localeCompare(a.started_at));
  const baseline = sorted.find((r) => r.mode === "BASELINE") ?? null;
  const autorecover = sorted.find((r) => r.mode === "AUTORECOVER") ?? null;

  const rateComparison: ComparisonChartPoint[] = [
    {
      metric: "Checkout Success",
      baseline: toPercent(baseline?.checkout_success_rate),
      autorecover: toPercent(autorecover?.checkout_success_rate),
      unit: "%",
    },
    {
      metric: "Availability",
      baseline: toPercent(baseline?.service_availability),
      autorecover: toPercent(autorecover?.service_availability),
      unit: "%",
    },
    {
      metric: "Recovery Success",
      baseline: toPercent(baseline?.recovery_success_rate),
      autorecover: toPercent(autorecover?.recovery_success_rate),
      unit: "%",
    },
  ];

  const latencyComparison: ComparisonChartPoint[] = [
    {
      metric: "p50 Latency",
      baseline: toRounded(baseline?.p50_latency_ms),
      autorecover: toRounded(autorecover?.p50_latency_ms),
      unit: "ms",
    },
    {
      metric: "p95 Latency",
      baseline: toRounded(baseline?.p95_latency_ms),
      autorecover: toRounded(autorecover?.p95_latency_ms),
      unit: "ms",
    },
  ];

  const runSeries: RunLatencyPoint[] = [...sorted]
    .reverse()
    .map((run) => ({
      runLabel: run.run_id.slice(0, 16),
      mode: run.mode,
      p50Ms: toRounded(run.p50_latency_ms),
      p95Ms: toRounded(run.p95_latency_ms),
      successRatePct: toPercent(run.checkout_success_rate),
    }));

  return {
    baseline,
    autorecover,
    rateComparison,
    latencyComparison,
    runSeries,
  };
}
