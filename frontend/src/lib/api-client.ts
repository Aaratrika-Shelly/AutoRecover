import type {
  ApiErrorEnvelope,
  ControlPlaneHealthResponse,
  DependencyGraphResponse,
  EvaluationMode,
  IncidentActionsResponse,
  IncidentDetailResponse,
  IncidentListResponse,
  IncidentStatus,
  InventoryRoutingConfig,
  ManualRecoveryActionRequest,
  ManualRecoveryActionResponse,
  MetricsResponse,
  ServicesListResponse,
  SeverityLevel,
  SimulationRunResponse,
  StartSimulationRequest,
  StopSimulationRequest,
} from "../types/control-plane";

export class ControlPlaneApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;
  readonly details?: Record<string, unknown>;

  constructor(
    message: string,
    options: {
      status: number;
      code: string;
      requestId?: string;
      details?: Record<string, unknown>;
    },
  ) {
    super(message);
    this.name = "ControlPlaneApiError";
    this.status = options.status;
    this.code = options.code;
    this.requestId = options.requestId;
    this.details = options.details;
  }
}

const PROXY_BASE = "/api/control-plane/v1";

function isErrorEnvelope(value: unknown): value is ApiErrorEnvelope {
  if (!value || typeof value !== "object") {
    return false;
  }
  const err = (value as Record<string, unknown>).error;
  return Boolean(
    err &&
      typeof err === "object" &&
      typeof (err as Record<string, unknown>).code === "string" &&
      typeof (err as Record<string, unknown>).message === "string",
  );
}

export async function requestControlPlane<T>(
  path: string,
  init: RequestInit = {},
  fetchImpl: typeof fetch = fetch,
): Promise<T> {
  const response = await fetchImpl(`${PROXY_BASE}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...init.headers,
    },
    cache: "no-store",
  });

  const text = await response.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    if (isErrorEnvelope(parsed)) {
      throw new ControlPlaneApiError(parsed.error.message, {
        status: response.status,
        code: parsed.error.code,
        requestId: parsed.error.request_id,
        details: parsed.error.details,
      });
    }
    throw new ControlPlaneApiError(
      `Control-Plane API request failed with HTTP ${response.status}`,
      {
        status: response.status,
        code: "HTTP_ERROR",
      },
    );
  }

  return parsed as T;
}

export interface ListIncidentsParams {
  status?: IncidentStatus;
  root_service?: string;
  severity?: SeverityLevel;
  limit?: number;
  next_token?: string;
}

export function buildQueryString(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") {
      search.set(key, String(value));
    }
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : "";
}

export function fetchHealth(fetchImpl?: typeof fetch): Promise<ControlPlaneHealthResponse> {
  return requestControlPlane<ControlPlaneHealthResponse>("/health", {}, fetchImpl);
}

export function fetchServices(fetchImpl?: typeof fetch): Promise<ServicesListResponse> {
  return requestControlPlane<ServicesListResponse>("/services", {}, fetchImpl);
}

export function fetchDependencyGraph(fetchImpl?: typeof fetch): Promise<DependencyGraphResponse> {
  return requestControlPlane<DependencyGraphResponse>("/dependency-graph", {}, fetchImpl);
}

export function fetchInventoryRouting(fetchImpl?: typeof fetch): Promise<InventoryRoutingConfig> {
  return requestControlPlane<InventoryRoutingConfig>("/routing/inventory", {}, fetchImpl);
}

export function fetchIncidents(
  params: ListIncidentsParams = {},
  fetchImpl?: typeof fetch,
): Promise<IncidentListResponse> {
  const qs = buildQueryString({
    status: params.status,
    root_service: params.root_service,
    severity: params.severity,
    limit: params.limit,
    next_token: params.next_token,
  });
  return requestControlPlane<IncidentListResponse>(`/incidents${qs}`, {}, fetchImpl);
}

export function fetchIncidentDetail(
  incidentId: string,
  fetchImpl?: typeof fetch,
): Promise<IncidentDetailResponse> {
  return requestControlPlane<IncidentDetailResponse>(
    `/incidents/${encodeURIComponent(incidentId)}`,
    {},
    fetchImpl,
  );
}

export function fetchIncidentActions(
  incidentId: string,
  params: { limit?: number; next_token?: string } = {},
  fetchImpl?: typeof fetch,
): Promise<IncidentActionsResponse> {
  const qs = buildQueryString({
    limit: params.limit,
    next_token: params.next_token,
  });
  return requestControlPlane<IncidentActionsResponse>(
    `/incidents/${encodeURIComponent(incidentId)}/actions${qs}`,
    {},
    fetchImpl,
  );
}

export function requestManualRecovery(
  payload: ManualRecoveryActionRequest,
  fetchImpl?: typeof fetch,
): Promise<ManualRecoveryActionResponse> {
  return requestControlPlane<ManualRecoveryActionResponse>(
    "/recovery/actions",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    fetchImpl,
  );
}

export function fetchMetrics(
  params: { run_id?: string; mode?: EvaluationMode } = {},
  fetchImpl?: typeof fetch,
): Promise<MetricsResponse> {
  const qs = buildQueryString({
    run_id: params.run_id,
    mode: params.mode,
  });
  return requestControlPlane<MetricsResponse>(`/metrics${qs}`, {}, fetchImpl);
}

export function fetchSimulationStatus(fetchImpl?: typeof fetch): Promise<SimulationRunResponse> {
  return requestControlPlane<SimulationRunResponse>("/simulations/flash-sale", {}, fetchImpl);
}

export function startFlashSaleSimulation(
  payload: StartSimulationRequest,
  fetchImpl?: typeof fetch,
): Promise<SimulationRunResponse> {
  return requestControlPlane<SimulationRunResponse>(
    "/simulations/flash-sale",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    fetchImpl,
  );
}

export function stopFlashSaleSimulation(
  payload: StopSimulationRequest,
  fetchImpl?: typeof fetch,
): Promise<SimulationRunResponse> {
  return requestControlPlane<SimulationRunResponse>(
    "/simulations/flash-sale/stop",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    fetchImpl,
  );
}
