import type {
  ControlPlaneHealthResponse,
  DependencyGraphResponse,
  EvaluationRunRecord,
  IncidentActionsResponse,
  IncidentDetailResponse,
  IncidentListResponse,
  InventoryRoutingConfig,
  MetricsResponse,
  ServicesListResponse,
  SimulationRunResponse,
  StartSimulationRequest,
  StopSimulationRequest,
} from "../types/control-plane";

interface MockState {
  simulation: SimulationRunResponse;
  runs: EvaluationRunRecord[];
}

const mockState: MockState = {
  simulation: {
    run_id: "",
    mode: null,
    status: "IDLE",
    started_at: null,
    completed_at: null,
    traffic_profile: {},
    fault_scenario: {},
    message: "Local UI mock adapter active (no live backend connected)",
  },
  runs: [
    {
      run_id: "mock-baseline-001",
      mode: "BASELINE",
      status: "COMPLETED",
      started_at: "2026-12-20T09:00:00Z",
      completed_at: "2026-12-20T09:05:00Z",
      traffic_profile: {
        generator: "mock-adapter",
        requests_per_second: 40,
        duration_seconds: 300,
      },
      fault_scenario: {
        target_service: "inventory-a",
        fault_type: "LATENCY",
      },
      mttd_seconds: 4.5,
      mttr_seconds: null,
      checkout_success_rate: 0.44,
      failed_orders: 112,
      p50_latency_ms: 890,
      p95_latency_ms: 2740,
      service_availability: 0.56,
      recovery_success_rate: 0.0,
      blast_radius_count: 2,
    },
    {
      run_id: "mock-autorecover-001",
      mode: "AUTORECOVER",
      status: "COMPLETED",
      started_at: "2026-12-20T09:10:00Z",
      completed_at: "2026-12-20T09:15:00Z",
      traffic_profile: {
        generator: "mock-adapter",
        requests_per_second: 40,
        duration_seconds: 300,
      },
      fault_scenario: {
        target_service: "inventory-a",
        fault_type: "LATENCY",
      },
      mttd_seconds: 4.1,
      mttr_seconds: 12.4,
      checkout_success_rate: 0.97,
      failed_orders: 6,
      p50_latency_ms: 142,
      p95_latency_ms: 390,
      service_availability: 0.99,
      recovery_success_rate: 1.0,
      blast_radius_count: 2,
    },
  ],
};

function nowIso(): string {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
}

function jsonResponse(body: unknown, status = 200): { status: number; body: unknown } {
  return { status, body };
}

export function handleMockControlPlaneRequest(
  method: string,
  path: string,
  payload?: unknown,
): { status: number; body: unknown } {
  const cleanPath = path.split("?")[0];

  if (method === "GET" && cleanPath === "/api/v1/health") {
    const res: ControlPlaneHealthResponse = {
      status: "healthy",
      service: "autorecover-mock-adapter",
      timestamp: nowIso(),
    };
    return jsonResponse(res);
  }

  if (method === "GET" && cleanPath === "/api/v1/services") {
    const res: ServicesListResponse = {
      services: [
        { id: "order-service", name: "Order Service", type: "workload", health: "healthy" },
        { id: "inventory-router", name: "Inventory Router", type: "workload", health: "healthy" },
        { id: "inventory-a", name: "Inventory A", type: "workload", health: "healthy" },
        { id: "inventory-b", name: "Inventory B", type: "workload", health: "healthy" },
        { id: "payment-queue", name: "Payment Queue", type: "infrastructure", health: "healthy" },
        { id: "payment-service", name: "Payment Service", type: "workload", health: "healthy" },
      ],
    };
    return jsonResponse(res);
  }

  if (method === "GET" && cleanPath === "/api/v1/dependency-graph") {
    const res: DependencyGraphResponse = {
      nodes: [
        { id: "order-service", name: "Order Service", type: "workload", health: "healthy" },
        { id: "inventory-router", name: "Inventory Router", type: "workload", health: "healthy" },
        { id: "inventory-a", name: "Inventory A", type: "workload", health: "healthy" },
        { id: "inventory-b", name: "Inventory B", type: "workload", health: "healthy" },
        { id: "payment-queue", name: "Payment Queue", type: "infrastructure", health: "healthy" },
        { id: "payment-service", name: "Payment Service", type: "workload", health: "healthy" },
      ],
      edges: [
        { source: "order-service", target: "inventory-router", relationship: "depends_on" },
        { source: "inventory-router", target: "inventory-a", relationship: "routes_to", metadata: { active: true } },
        { source: "inventory-router", target: "inventory-b", relationship: "routes_to", metadata: { active: false } },
        { source: "order-service", target: "payment-queue", relationship: "publishes_to" },
        { source: "payment-service", target: "payment-queue", relationship: "consumes_from" },
      ],
    };
    return jsonResponse(res);
  }

  if (method === "GET" && cleanPath === "/api/v1/routing/inventory") {
    const res: InventoryRoutingConfig = {
      config_id: "inventory-routing",
      active_inventory: "inventory-a",
      standby_inventory: "inventory-b",
      targets: {
        "inventory-a": { circuit_breaker_state: "CLOSED", failure_count: 0 },
        "inventory-b": { circuit_breaker_state: "CLOSED", failure_count: 0 },
      },
      version: 1,
      updated_at: nowIso(),
      updated_by: "mock-adapter",
    };
    return jsonResponse(res);
  }

  if (method === "GET" && cleanPath === "/api/v1/incidents") {
    const res: IncidentListResponse = {
      incidents: [
        {
          incident_id: "inc-mock-001",
          root_service: "inventory-a",
          failure_type: "HIGH_LATENCY",
          severity: "HIGH",
          status: "RECOVERED",
          blast_radius: ["inventory-router", "order-service"],
          recovery_action_id: "act-mock-001",
          retry_count: 1,
          summary: "Inventory A p95 latency exceeded threshold during flash sale",
          detected_at: "2026-12-20T09:10:30Z",
          updated_at: "2026-12-20T09:10:42Z",
          resolved_at: "2026-12-20T09:10:42Z",
        },
      ],
      next_token: null,
    };
    return jsonResponse(res);
  }

  if (method === "GET" && cleanPath.startsWith("/api/v1/incidents/") && cleanPath.endsWith("/actions")) {
    const incidentId = cleanPath.split("/")[4] ?? "unknown";
    const res: IncidentActionsResponse = {
      incident_id: incidentId,
      actions:
        incidentId === "inc-mock-001"
          ? [
              {
                action_id: "act-mock-001",
                incident_id: "inc-mock-001",
                policy_id: "pol-inventory-failover",
                action_type: "INVENTORY_FAILOVER",
                target_service: "inventory-b",
                status: "SUCCEEDED",
                attempt_number: 1,
                idempotency_key: "inc-mock-001:INVENTORY_FAILOVER:attempt-1",
                requested_at: "2026-12-20T09:10:34Z",
                started_at: "2026-12-20T09:10:34Z",
                completed_at: "2026-12-20T09:10:38Z",
                message: "Opened inventory-a breaker and failed over to healthy inventory-b",
                suppression_reason: null,
              },
            ]
          : [],
      next_token: null,
    };
    return jsonResponse(res);
  }

  if (method === "GET" && cleanPath === "/api/v1/incidents/inc-mock-001") {
    const detail: IncidentDetailResponse = {
      incident: {
        incident_id: "inc-mock-001",
        root_service: "inventory-a",
        failure_type: "HIGH_LATENCY",
        severity: "HIGH",
        status: "RECOVERED",
        blast_radius: ["inventory-router", "order-service"],
        recovery_action_id: "act-mock-001",
        retry_count: 1,
        summary: "Inventory A p95 latency exceeded threshold during flash sale",
        detected_at: "2026-12-20T09:10:30Z",
        updated_at: "2026-12-20T09:10:42Z",
        resolved_at: "2026-12-20T09:10:42Z",
      },
      audit_logs: [
        {
          audit_id: "audit-1",
          incident_id: "inc-mock-001",
          actor: "recovery-worker",
          operation: "INCIDENT_DETECTED",
          occurred_at: "2026-12-20T09:10:30Z",
          outcome: "SUCCEEDED",
          details: {},
        },
        {
          audit_id: "audit-2",
          incident_id: "inc-mock-001",
          actor: "recovery-worker",
          operation: "BLAST_RADIUS_ANALYZED",
          occurred_at: "2026-12-20T09:10:32Z",
          outcome: "SUCCEEDED",
          details: { affected_services: ["inventory-router", "order-service"] },
        },
        {
          audit_id: "audit-3",
          incident_id: "inc-mock-001",
          action_id: "act-mock-001",
          actor: "recovery-worker",
          operation: "RECOVERY_POLICY_EVALUATED",
          occurred_at: "2026-12-20T09:10:34Z",
          outcome: "EXECUTABLE",
          details: { action_type: "INVENTORY_FAILOVER", target_service: "inventory-b" },
        },
        {
          audit_id: "audit-4",
          incident_id: "inc-mock-001",
          action_id: "act-mock-001",
          actor: "recovery-worker",
          operation: "UPDATE_INVENTORY_ROUTING",
          occurred_at: "2026-12-20T09:10:38Z",
          outcome: "SUCCEEDED",
          details: { new_active_inventory: "inventory-b" },
        },
        {
          audit_id: "audit-5",
          incident_id: "inc-mock-001",
          action_id: "act-mock-001",
          actor: "recovery-worker",
          operation: "POST_RECOVERY_VERIFICATION",
          occurred_at: "2026-12-20T09:10:42Z",
          outcome: "SUCCEEDED",
          details: { order_id: "order-verify-mock", duration_ms: 148 },
        },
      ],
    };
    return jsonResponse(detail);
  }

  if (method === "GET" && cleanPath.startsWith("/api/v1/incidents/")) {
    return jsonResponse(
      {
        error: {
          code: "NOT_FOUND",
          message: "Incident not found in local mock adapter",
        },
      },
      404,
    );
  }

  if (method === "GET" && cleanPath === "/api/v1/metrics") {
    const res: MetricsResponse = { runs: mockState.runs };
    return jsonResponse(res);
  }

  if (method === "GET" && cleanPath === "/api/v1/simulations/flash-sale") {
    return jsonResponse(mockState.simulation);
  }

  if (method === "POST" && cleanPath === "/api/v1/simulations/flash-sale") {
    if (mockState.simulation.status === "STARTED" || mockState.simulation.status === "RUNNING") {
      return jsonResponse(
        {
          error: {
            code: "STATE_CONFLICT",
            message: `Simulation run '${mockState.simulation.run_id}' is already in progress`,
          },
        },
        409,
      );
    }
    const req = (payload ?? {}) as Partial<StartSimulationRequest>;
    const mode = req.mode ?? "AUTORECOVER";
    const rps = Number(req.requests_per_second ?? 40);
    const duration = Number(req.duration_seconds ?? 60);
    const runId = `mock-${mode.toLowerCase()}-${Date.now().toString(36)}`;
    const startedAt = nowIso();
    mockState.simulation = {
      run_id: runId,
      mode,
      status: "STARTED",
      started_at: startedAt,
      completed_at: null,
      traffic_profile: {
        generator: "mock-adapter",
        requests_per_second: rps,
        duration_seconds: duration,
        total_requests: rps * duration,
      },
      fault_scenario: {
        target_service: req.target_service ?? "inventory-a",
        fault_type: req.fault_type ?? "LATENCY",
        injected_at: startedAt,
      },
      message: "Flash-sale simulation started (local mock adapter)",
    };
    return jsonResponse(mockState.simulation, 202);
  }

  if (method === "POST" && cleanPath === "/api/v1/simulations/flash-sale/stop") {
    const req = (payload ?? {}) as Partial<StopSimulationRequest>;
    if (!req.run_id || req.run_id !== mockState.simulation.run_id) {
      return jsonResponse(
        {
          error: {
            code: "NOT_FOUND",
            message: `Simulation run not found: ${req.run_id ?? "unknown"}`,
          },
        },
        404,
      );
    }
    mockState.simulation = {
      ...mockState.simulation,
      status: "STOPPED",
      completed_at: nowIso(),
      message: "Flash-sale simulation stopped (local mock adapter)",
    };
    return jsonResponse(mockState.simulation, 200);
  }

  return jsonResponse(
    {
      error: {
        code: "NOT_FOUND",
        message: `Unsupported mock endpoint: ${method} ${cleanPath}`,
      },
    },
    404,
  );
}

export type MockIncidentDetailUnused = IncidentDetailResponse;
