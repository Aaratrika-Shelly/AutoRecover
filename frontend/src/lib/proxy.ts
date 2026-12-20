import { handleMockControlPlaneRequest } from "./mock-adapter";

const ALLOWED_GET_PATTERNS: readonly RegExp[] = [
  /^\/api\/v1\/health$/,
  /^\/api\/v1\/services$/,
  /^\/api\/v1\/dependency-graph$/,
  /^\/api\/v1\/routing\/inventory$/,
  /^\/api\/v1\/incidents$/,
  /^\/api\/v1\/incidents\/[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/,
  /^\/api\/v1\/incidents\/[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\/actions$/,
  /^\/api\/v1\/recovery\/actions\/[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/,
  /^\/api\/v1\/metrics$/,
  /^\/api\/v1\/simulations\/flash-sale$/,
];

const ALLOWED_POST_PATTERNS: readonly RegExp[] = [
  /^\/api\/v1\/recovery\/actions$/,
  /^\/api\/v1\/simulations\/flash-sale$/,
  /^\/api\/v1\/simulations\/flash-sale\/stop$/,
];

export interface ProxyEnv {
  controlPlaneApiUrl?: string;
  dashboardApiKey?: string;
  operatorApiKey?: string;
  useMock?: boolean;
}

export interface ProxyRequest {
  method: "GET" | "POST";
  pathSegments: string[];
  queryString?: string;
  bodyText?: string;
}

export interface ProxyResult {
  status: number;
  body: unknown;
}

export function buildUpstreamPath(pathSegments: string[]): string | null {
  if (!pathSegments.length) {
    return null;
  }
  for (const segment of pathSegments) {
    if (!segment || segment === "." || segment === ".." || segment.includes("/")) {
      return null;
    }
  }
  return `/api/${pathSegments.join("/")}`;
}

export function isAllowedControlPlanePath(method: "GET" | "POST", path: string): boolean {
  const patterns = method === "GET" ? ALLOWED_GET_PATTERNS : ALLOWED_POST_PATTERNS;
  return patterns.some((pattern) => pattern.test(path));
}

export function resolveProxyAuthHeaders(
  method: "GET" | "POST",
  env: ProxyEnv,
): Record<string, string> | null {
  if (method === "GET") {
    if (env.dashboardApiKey) {
      return { "X-Dashboard-API-Key": env.dashboardApiKey };
    }
    if (env.operatorApiKey) {
      return { "X-Operator-API-Key": env.operatorApiKey };
    }
    return null;
  }

  if (env.operatorApiKey) {
    return { "X-Operator-API-Key": env.operatorApiKey };
  }
  return null;
}

export async function forwardControlPlaneRequest(
  req: ProxyRequest,
  env: ProxyEnv,
  fetchImpl: typeof fetch = fetch,
): Promise<ProxyResult> {
  const path = buildUpstreamPath(req.pathSegments);
  if (!path || !isAllowedControlPlanePath(req.method, path)) {
    return {
      status: 404,
      body: {
        error: {
          code: "NOT_FOUND",
          message: "Requested Control-Plane endpoint is not exposed by the dashboard proxy",
        },
      },
    };
  }

  const baseUrl = (env.controlPlaneApiUrl ?? "").trim().replace(/\/+$/, "");
  if (!baseUrl) {
    if (env.useMock) {
      let parsedBody: unknown = undefined;
      if (req.bodyText) {
        try {
          parsedBody = JSON.parse(req.bodyText);
        } catch {
          return {
            status: 400,
            body: {
              error: {
                code: "BAD_REQUEST",
                message: "Request body must be valid JSON",
              },
            },
          };
        }
      }
      return handleMockControlPlaneRequest(req.method, path, parsedBody);
    }

    return {
      status: 503,
      body: {
        error: {
          code: "SERVICE_UNAVAILABLE",
          message:
            "CONTROL_PLANE_API_URL is not configured on the dashboard server. Set CONTROL_PLANE_API_URL or enable AUTORECOVER_USE_MOCK=true for local UI development.",
        },
      },
    };
  }

  const authHeaders = resolveProxyAuthHeaders(req.method, env);
  if (!authHeaders) {
    return {
      status: 503,
      body: {
        error: {
          code: "SERVICE_UNAVAILABLE",
          message:
            req.method === "POST"
              ? "OPERATOR_API_KEY is not configured on the dashboard server."
              : "DASHBOARD_API_KEY is not configured on the dashboard server.",
        },
      },
    };
  }

  const targetUrl = req.queryString ? `${baseUrl}${path}?${req.queryString}` : `${baseUrl}${path}`;
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...authHeaders,
  };
  if (req.method === "POST") {
    headers["Content-Type"] = "application/json";
  }

  try {
    const upstream = await fetchImpl(targetUrl, {
      method: req.method,
      headers,
      body: req.method === "POST" ? req.bodyText : undefined,
      cache: "no-store",
    });

    const text = await upstream.text();
    let parsed: unknown = {};
    if (text) {
      try {
        parsed = JSON.parse(text);
      } catch {
        parsed = {
          error: {
            code: "BAD_GATEWAY",
            message: "Control-Plane API returned a non-JSON response",
          },
        };
      }
    }
    return { status: upstream.status, body: parsed };
  } catch (err) {
    const msg = err instanceof Error ? err.message : "Network error";
    return {
      status: 502,
      body: {
        error: {
          code: "SERVICE_UNAVAILABLE",
          message: `Failed reaching Control-Plane API: ${msg}`,
        },
      },
    };
  }
}
