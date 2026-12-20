# AutoRecover Frontend Dashboard

Next.js + React + Tailwind CSS dashboard for AutoRecover (`Aaratrika-Shelly/AutoRecover#18`, `#19`, `#20`, `#21`).

## Architecture & Security

- **Server-Side Proxy (`src/app/api/control-plane/[...path]/route.ts`):** All browser requests go through `/api/control-plane/*`. The Next.js server attaches `X-Dashboard-API-Key` (`GET`) or `X-Operator-API-Key` (`POST`) from server-only environment variables so secrets are never embedded in client bundles.
- **TanStack Query Foundation (`src/components/providers/QueryProvider.tsx`, `src/lib/api-client.ts`, `src/lib/query-keys.ts`):** Centralizes typed API access, unified `ControlPlaneApiError` parsing, and polling intervals.
- **Modular Layout (`src/components/layout/DashboardShell.tsx`, `src/components/simulation/SimulationControlsPanel.tsx`):** Owns the navigation shell, backend health indicator, flash-sale simulation controls, and modular integration slots for React Flow Topology (`#20`) and Incident Timeline & Metrics (`#21`).

## Environment Variables

Copy `.env.example` to `.env.local`:

```bash
cp .env.example .env.local
```

| Variable | Required | Description |
|---|---|---|
| `CONTROL_PLANE_API_URL` | Yes (for live backend) | Deployed Control-Plane API Gateway base URL (e.g., `https://<id>.execute-api.<region>.amazonaws.com/Prod`) |
| `DASHBOARD_API_KEY` | Yes (for live backend) | Read API key attached to `GET` proxy calls |
| `OPERATOR_API_KEY` | Yes (for operator controls) | Operator API key attached to `POST` proxy calls (`simulations`, `recovery/actions`) |
| `AUTORECOVER_USE_MOCK` | No | Set to `true` only for isolated local UI development when `CONTROL_PLANE_API_URL` is unset |

## Local Development & Verification

```bash
cd frontend
npm ci
npm run dev        # http://localhost:3000
npm test           # Unit & proxy tests
npm run typecheck  # TypeScript check
npm run lint       # ESLint
npm run build      # Production Next.js build
```
