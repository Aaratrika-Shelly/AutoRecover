import assert from "node:assert/strict";
import test from "node:test";

import {
  ControlPlaneApiError,
  fetchHealth,
  fetchIncidents,
  fetchSimulationStatus,
  startFlashSaleSimulation,
  stopFlashSaleSimulation,
} from "../api-client";
import {
  forwardControlPlaneRequest,
  isAllowedControlPlanePath,
  resolveProxyAuthHeaders,
} from "../proxy";
import { queryKeys } from "../query-keys";
import {
  canStartSimulation,
  canStopSimulation,
  isSimulationActive,
  validateSimulationConfig,
} from "../simulation-utils";

test("proxy path whitelist blocks traversal and unapproved paths", () => {
  assert.equal(isAllowedControlPlanePath("GET", "/api/v1/health"), true);
  assert.equal(isAllowedControlPlanePath("GET", "/api/v1/incidents/inc-001/actions"), true);
  assert.equal(isAllowedControlPlanePath("POST", "/api/v1/simulations/flash-sale"), true);
  assert.equal(isAllowedControlPlanePath("POST", "/api/v1/simulations/flash-sale/stop"), true);
  assert.equal(isAllowedControlPlanePath("POST", "/api/v1/recovery/actions"), true);
  assert.equal(isAllowedControlPlanePath("GET", "/api/v1/admin/secrets"), false);
  assert.equal(isAllowedControlPlanePath("POST", "/api/v1/incidents"), false);
});

test("proxy attaches appropriate server-side credentials without exposing dashboard-only keys to POST", () => {
  assert.deepEqual(
    resolveProxyAuthHeaders("GET", { dashboardApiKey: "dash-secret" }),
    { "X-Dashboard-API-Key": "dash-secret" },
  );
  assert.deepEqual(
    resolveProxyAuthHeaders("GET", { operatorApiKey: "op-secret" }),
    { "X-Operator-API-Key": "op-secret" },
  );
  assert.equal(
    resolveProxyAuthHeaders("POST", { dashboardApiKey: "dash-secret" }),
    null,
  );
  assert.deepEqual(
    resolveProxyAuthHeaders("POST", { operatorApiKey: "op-secret" }),
    { "X-Operator-API-Key": "op-secret" },
  );
});

test("proxy fails closed when backend URL is missing and mock mode is disabled", async () => {
  const res = await forwardControlPlaneRequest(
    { method: "GET", pathSegments: ["v1", "health"] },
    { controlPlaneApiUrl: "", useMock: false },
  );
  assert.equal(res.status, 503);
  assert.equal((res.body as { error: { code: string } }).error.code, "SERVICE_UNAVAILABLE");
});

test("proxy routes to upstream Control-Plane API with query string and API key", async () => {
  let capturedUrl = "";
  let capturedHeaders: Record<string, string> = {};

  const fakeFetch: typeof fetch = async (input, init) => {
    capturedUrl = String(input);
    capturedHeaders = (init?.headers ?? {}) as Record<string, string>;
    return new Response(
      JSON.stringify({ incidents: [], next_token: null }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  };

  const res = await forwardControlPlaneRequest(
    {
      method: "GET",
      pathSegments: ["v1", "incidents"],
      queryString: "status=RECOVERING&limit=10",
    },
    {
      controlPlaneApiUrl: "https://cp.example.com/Prod/",
      dashboardApiKey: "dash-123",
    },
    fakeFetch,
  );

  assert.equal(res.status, 200);
  assert.equal(capturedUrl, "https://cp.example.com/Prod/api/v1/incidents?status=RECOVERING&limit=10");
  assert.equal(capturedHeaders["X-Dashboard-API-Key"], "dash-123");
});

test("proxy isolated mock adapter supports start and stop simulation lifecycle", async () => {
  const env = { controlPlaneApiUrl: "", useMock: true };

  const initial = await forwardControlPlaneRequest(
    { method: "GET", pathSegments: ["v1", "simulations", "flash-sale"] },
    env,
  );
  assert.equal(initial.status, 200);
  assert.equal((initial.body as { status: string }).status, "IDLE");

  const started = await forwardControlPlaneRequest(
    {
      method: "POST",
      pathSegments: ["v1", "simulations", "flash-sale"],
      bodyText: JSON.stringify({
        mode: "AUTORECOVER",
        requests_per_second: 50,
        duration_seconds: 120,
        fault_type: "LATENCY",
        target_service: "inventory-a",
      }),
    },
    env,
  );
  assert.equal(started.status, 202);
  const runId = (started.body as { run_id: string }).run_id;
  assert.ok(runId.startsWith("mock-autorecover-"));

  // Duplicate start while running returns 409 conflict
  const conflict = await forwardControlPlaneRequest(
    {
      method: "POST",
      pathSegments: ["v1", "simulations", "flash-sale"],
      bodyText: JSON.stringify({ mode: "AUTORECOVER" }),
    },
    env,
  );
  assert.equal(conflict.status, 409);

  const stopped = await forwardControlPlaneRequest(
    {
      method: "POST",
      pathSegments: ["v1", "simulations", "flash-sale", "stop"],
      bodyText: JSON.stringify({ run_id: runId }),
    },
    env,
  );
  assert.equal(stopped.status, 200);
  assert.equal((stopped.body as { status: string }).status, "STOPPED");
});

test("api-client parses backend responses and unified error envelopes", async () => {
  const healthFetch: typeof fetch = async (input) => {
    assert.equal(String(input), "/api/control-plane/v1/health");
    return new Response(
      JSON.stringify({ status: "healthy", service: "autorecover-api", timestamp: "2026-12-20T00:00:00Z" }),
      { status: 200 },
    );
  };
  const health = await fetchHealth(healthFetch);
  assert.equal(health.status, "healthy");

  const incidentsFetch: typeof fetch = async (input) => {
    assert.equal(
      String(input),
      "/api/control-plane/v1/incidents?status=RECOVERING&severity=HIGH&limit=20",
    );
    return new Response(JSON.stringify({ incidents: [], next_token: null }), { status: 200 });
  };
  const list = await fetchIncidents({ status: "RECOVERING", severity: "HIGH", limit: 20 }, incidentsFetch);
  assert.deepEqual(list.incidents, []);

  const errorFetch: typeof fetch = async () =>
    new Response(
      JSON.stringify({
        error: {
          code: "STATE_CONFLICT",
          message: "Simulation already running",
          request_id: "req-99",
        },
      }),
      { status: 409 },
    );

  await assert.rejects(
    () =>
      startFlashSaleSimulation(
        {
          mode: "AUTORECOVER",
          requests_per_second: 40,
          duration_seconds: 60,
          fault_type: "LATENCY",
          target_service: "inventory-a",
        },
        errorFetch,
      ),
    (err: unknown) =>
      err instanceof ControlPlaneApiError &&
      err.status === 409 &&
      err.code === "STATE_CONFLICT" &&
      err.requestId === "req-99",
  );

  const statusFetch: typeof fetch = async (input) => {
    assert.equal(String(input), "/api/control-plane/v1/simulations/flash-sale");
    return new Response(
      JSON.stringify({
        run_id: "sim-1",
        status: "STARTED",
        traffic_profile: {},
        fault_scenario: {},
        message: "started",
      }),
      { status: 200 },
    );
  };
  const sim = await fetchSimulationStatus(statusFetch);
  assert.equal(sim.run_id, "sim-1");

  const stopFetch: typeof fetch = async (input, init) => {
    assert.equal(String(input), "/api/control-plane/v1/simulations/flash-sale/stop");
    assert.equal(init?.method, "POST");
    return new Response(
      JSON.stringify({
        run_id: "sim-1",
        status: "STOPPED",
        traffic_profile: {},
        fault_scenario: {},
        message: "stopped",
      }),
      { status: 200 },
    );
  };
  const stopped = await stopFlashSaleSimulation({ run_id: "sim-1" }, stopFetch);
  assert.equal(stopped.status, "STOPPED");
});

test("simulation controls helpers guard duplicate and invalid submissions", () => {
  assert.equal(isSimulationActive("STARTED"), true);
  assert.equal(isSimulationActive("RUNNING"), true);
  assert.equal(isSimulationActive("IDLE"), false);
  assert.equal(isSimulationActive("STOPPED"), false);

  assert.equal(canStartSimulation({ status: "IDLE", isStarting: false, isStopping: false }), true);
  assert.equal(canStartSimulation({ status: "STARTED", isStarting: false, isStopping: false }), false);
  assert.equal(canStartSimulation({ status: "IDLE", isStarting: true, isStopping: false }), false);

  assert.equal(canStopSimulation({ status: "STARTED", runId: "sim-1", isStarting: false, isStopping: false }), true);
  assert.equal(canStopSimulation({ status: "IDLE", runId: null, isStarting: false, isStopping: false }), false);
  assert.equal(canStopSimulation({ status: "STARTED", runId: "sim-1", isStarting: false, isStopping: true }), false);

  assert.equal(
    validateSimulationConfig({
      mode: "AUTORECOVER",
      requests_per_second: 0,
      duration_seconds: 60,
      fault_type: "LATENCY",
      target_service: "inventory-a",
    }) !== null,
    true,
  );
  assert.equal(
    validateSimulationConfig({
      mode: "BASELINE",
      requests_per_second: 40,
      duration_seconds: 60,
      fault_type: "ERROR_RATE",
      target_service: "inventory-a",
    }),
    null,
  );
  assert.deepEqual(queryKeys.incidentDetail("inc-1"), ["control-plane", "incidents", "inc-1"]);
});
