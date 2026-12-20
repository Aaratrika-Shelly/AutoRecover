import type { StartSimulationRequest } from "../types/control-plane";

export const ACTIVE_SIMULATION_STATUSES = new Set(["STARTED", "RUNNING", "STOPPING"]);

export function isSimulationActive(status?: string | null): boolean {
  if (!status) {
    return false;
  }
  return ACTIVE_SIMULATION_STATUSES.has(status.toUpperCase());
}

export function canStartSimulation(options: {
  status?: string | null;
  isStarting: boolean;
  isStopping: boolean;
}): boolean {
  if (options.isStarting || options.isStopping) {
    return false;
  }
  return !isSimulationActive(options.status);
}

export function canStopSimulation(options: {
  status?: string | null;
  runId?: string | null;
  isStarting: boolean;
  isStopping: boolean;
}): boolean {
  if (options.isStarting || options.isStopping) {
    return false;
  }
  if (!options.runId) {
    return false;
  }
  const normalized = (options.status ?? "").toUpperCase();
  return normalized === "STARTED" || normalized === "RUNNING";
}

export function validateSimulationConfig(input: StartSimulationRequest): string | null {
  if (!Number.isInteger(input.requests_per_second) || input.requests_per_second < 1 || input.requests_per_second > 500) {
    return "Requests per second must be an integer between 1 and 500.";
  }
  if (!Number.isInteger(input.duration_seconds) || input.duration_seconds < 5 || input.duration_seconds > 1800) {
    return "Duration must be an integer between 5 and 1800 seconds.";
  }
  return null;
}

export function formatSimulationBadgeTone(status?: string | null): string {
  const normalized = (status ?? "IDLE").toUpperCase();
  if (normalized === "STARTED" || normalized === "RUNNING") {
    return "border-emerald-700/70 bg-emerald-950/60 text-emerald-300";
  }
  if (normalized === "STOPPING") {
    return "border-amber-700/70 bg-amber-950/60 text-amber-300";
  }
  if (normalized === "FAILED") {
    return "border-red-700/70 bg-red-950/60 text-red-300";
  }
  if (normalized === "COMPLETED" || normalized === "STOPPED") {
    return "border-blue-700/70 bg-blue-950/60 text-blue-300";
  }
  return "border-slate-700 bg-slate-900/70 text-slate-300";
}
