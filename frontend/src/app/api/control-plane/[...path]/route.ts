import { NextRequest, NextResponse } from "next/server";

import { forwardControlPlaneRequest, type ProxyEnv } from "@/lib/proxy";

function readProxyEnv(): ProxyEnv {
  return {
    controlPlaneApiUrl: process.env.CONTROL_PLANE_API_URL,
    dashboardApiKey: process.env.DASHBOARD_API_KEY,
    operatorApiKey: process.env.OPERATOR_API_KEY,
    useMock: process.env.AUTORECOVER_USE_MOCK === "true",
  };
}

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  const { path } = await context.params;
  const queryString = request.nextUrl.searchParams.toString();
  const result = await forwardControlPlaneRequest(
    {
      method: "GET",
      pathSegments: path,
      queryString: queryString || undefined,
    },
    readProxyEnv(),
  );
  return NextResponse.json(result.body, { status: result.status });
}

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  const { path } = await context.params;
  const queryString = request.nextUrl.searchParams.toString();
  const bodyText = await request.text();
  const result = await forwardControlPlaneRequest(
    {
      method: "POST",
      pathSegments: path,
      queryString: queryString || undefined,
      bodyText: bodyText || undefined,
    },
    readProxyEnv(),
  );
  return NextResponse.json(result.body, { status: result.status });
}
