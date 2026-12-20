import type { EvaluationMode } from "../types/control-plane";

export const queryKeys = {
  health: ["control-plane", "health"] as const,
  services: ["control-plane", "services"] as const,
  dependencyGraph: ["control-plane", "dependency-graph"] as const,
  routing: ["control-plane", "routing", "inventory"] as const,
  incidents: (filters?: Record<string, unknown>) =>
    ["control-plane", "incidents", filters ?? {}] as const,
  incidentDetail: (incidentId: string) =>
    ["control-plane", "incidents", incidentId] as const,
  incidentActions: (incidentId: string) =>
    ["control-plane", "incidents", incidentId, "actions"] as const,
  metrics: (filters?: { run_id?: string; mode?: EvaluationMode }) =>
    ["control-plane", "metrics", filters ?? {}] as const,
  simulation: ["control-plane", "simulation", "flash-sale"] as const,
};
