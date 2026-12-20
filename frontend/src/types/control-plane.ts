export type ServiceHealth = "healthy" | "degraded" | "unhealthy" | "unknown";

export type EdgeRelationship =
  | "depends_on"
  | "routes_to"
  | "publishes_to"
  | "consumes_from";

export type CircuitBreakerState = "CLOSED" | "OPEN" | "HALF_OPEN";

export type IncidentStatus =
  | "DETECTED"
  | "DIAGNOSING"
  | "RECOVERING"
  | "VERIFYING"
  | "RECOVERED"
  | "RECOVERY_FAILED"
  | "MANUAL_INTERVENTION_REQUIRED";

export type FailureType =
  | "HIGH_LATENCY"
  | "UNAVAILABLE"
  | "HIGH_ERROR_RATE"
  | "THROTTLING"
  | "QUEUE_BACKLOG"
  | "UNKNOWN";

export type SeverityLevel = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";

export type ActionType =
  | "INVENTORY_FAILOVER"
  | "OPEN_CIRCUIT_BREAKER"
  | "QUEUE_BACKLOG_MITIGATION"
  | "TRAFFIC_THROTTLING";

export type ActionStatus =
  | "REQUESTED"
  | "RUNNING"
  | "SUCCEEDED"
  | "FAILED"
  | "REJECTED";

export type EvaluationMode = "BASELINE" | "AUTORECOVER";

export type FaultType = "LATENCY" | "UNAVAILABLE" | "ERROR_RATE";

export type InventoryTarget = "inventory-a" | "inventory-b";

export interface ApiErrorDetail {
  code: string;
  message: string;
  request_id?: string;
  details?: Record<string, unknown>;
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail;
}

export interface ControlPlaneHealthResponse {
  status: "healthy";
  service: string;
  timestamp: string;
}

export interface ServiceNode {
  id: string;
  name: string;
  type: string;
  health: ServiceHealth;
  observed_at?: string | null;
  metadata?: Record<string, unknown>;
}

export interface ServicesListResponse {
  services: ServiceNode[];
}

export interface DependencyEdge {
  source: string;
  target: string;
  relationship: EdgeRelationship;
  metadata?: Record<string, unknown>;
}

export interface DependencyGraphResponse {
  nodes: ServiceNode[];
  edges: DependencyEdge[];
}

export interface TargetCircuitBreakerState {
  circuit_breaker_state: CircuitBreakerState;
  failure_count: number;
  opened_at?: string | null;
  cooldown_until?: string | null;
}

export interface InventoryRoutingConfig {
  config_id: string;
  active_inventory: string;
  standby_inventory: string;
  targets: Record<string, TargetCircuitBreakerState>;
  cooldown_until?: string | null;
  version: number;
  updated_at?: string | null;
  updated_by?: string | null;
  reason?: string | null;
}

export interface IncidentRecord {
  incident_id: string;
  root_service: string;
  failure_type: FailureType;
  severity: SeverityLevel;
  status: IncidentStatus;
  blast_radius: string[];
  recovery_action_id?: string | null;
  retry_count: number;
  summary?: string | null;
  detected_at: string;
  updated_at: string;
  resolved_at?: string | null;
}

export interface AuditLogRecord {
  audit_id: string;
  incident_id: string;
  action_id?: string | null;
  actor: string;
  operation: string;
  occurred_at: string;
  outcome: string;
  details: Record<string, unknown>;
}

export interface IncidentListResponse {
  incidents: IncidentRecord[];
  next_token?: string | null;
}

export interface IncidentDetailResponse {
  incident: IncidentRecord;
  audit_logs: AuditLogRecord[];
}

export interface RecoveryActionRecord {
  action_id: string;
  incident_id: string;
  policy_id?: string | null;
  action_type: ActionType;
  target_service: string;
  status: ActionStatus;
  attempt_number: number;
  idempotency_key: string;
  operator_idempotency_key?: string | null;
  requested_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  message: string;
  suppression_reason?: string | null;
}

export interface IncidentActionsResponse {
  incident_id: string;
  actions: RecoveryActionRecord[];
  next_token?: string | null;
}

export interface ManualRecoveryActionRequest {
  incident_id: string;
  action_type: ActionType;
  target_service: string;
  idempotency_key: string;
}

export interface ManualRecoveryActionResponse {
  action_id: string;
  incident_id: string;
  status: ActionStatus;
  message: string;
}

export interface EvaluationRunRecord {
  run_id: string;
  mode: EvaluationMode;
  status?: string;
  started_at: string;
  completed_at?: string | null;
  traffic_profile: Record<string, unknown>;
  fault_scenario: Record<string, unknown>;
  mttd_seconds?: number | null;
  mttr_seconds?: number | null;
  checkout_success_rate?: number | null;
  failed_orders?: number | null;
  p50_latency_ms?: number | null;
  p95_latency_ms?: number | null;
  service_availability?: number | null;
  recovery_success_rate?: number | null;
  blast_radius_count?: number | null;
}

export interface MetricsResponse {
  runs: EvaluationRunRecord[];
}

export interface StartSimulationRequest {
  mode: EvaluationMode;
  requests_per_second: number;
  duration_seconds: number;
  fault_type: FaultType;
  target_service: InventoryTarget;
}

export interface StopSimulationRequest {
  run_id: string;
}

export interface SimulationRunResponse {
  run_id: string;
  mode?: EvaluationMode | null;
  status: string;
  started_at?: string | null;
  completed_at?: string | null;
  traffic_profile: Record<string, unknown>;
  fault_scenario: Record<string, unknown>;
  message: string;
}
