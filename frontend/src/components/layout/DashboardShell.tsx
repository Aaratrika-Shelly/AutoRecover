"use client";

import type { ReactNode } from "react";
import { Activity, AlertCircle, CheckCircle2, ShieldCheck } from "lucide-react";

import { useControlPlaneHealth } from "@/hooks/useControlPlaneHealth";

const NAV_ITEMS = [
  { href: "#overview", label: "Overview" },
  { href: "#topology", label: "Topology" },
  { href: "#incidents", label: "Incident Timeline" },
  { href: "#metrics", label: "Metrics" },
] as const;

export function DashboardShell({ children }: { children: ReactNode }) {
  const healthQuery = useControlPlaneHealth();

  const isHealthy = healthQuery.data?.status === "healthy";
  const isMock = healthQuery.data?.service === "autorecover-mock-adapter";

  return (
    <div className="min-h-screen bg-[#020617] text-slate-100">
      <header className="sticky top-0 z-20 border-b border-slate-800/90 bg-[#020617]/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1450px] flex-wrap items-center justify-between gap-4 px-5 py-4 md:px-8">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-blue-500/40 bg-blue-950/60 text-blue-400">
              <ShieldCheck size={20} />
            </div>
            <div>
              <div className="text-xs font-semibold tracking-wider text-blue-400 uppercase">
                AutoRecover Control Plane
              </div>
              <h1 className="text-lg font-semibold text-slate-100 md:text-xl">
                Autonomous Resilience Dashboard
              </h1>
            </div>
          </div>

          <nav aria-label="Dashboard sections" className="flex flex-wrap items-center gap-2">
            {NAV_ITEMS.map((item) => (
              <a
                key={item.href}
                href={item.href}
                className="rounded-lg border border-transparent px-3 py-1.5 text-sm text-slate-300 transition hover:border-slate-700 hover:bg-slate-900 hover:text-white"
              >
                {item.label}
              </a>
            ))}
          </nav>

          <div className="flex items-center gap-2">
            {healthQuery.isLoading ? (
              <span className="status">
                <Activity size={14} className="animate-pulse text-blue-400" />
                Connecting API...
              </span>
            ) : healthQuery.isError ? (
              <span className="status border-red-800/70 bg-red-950/40 text-red-300">
                <AlertCircle size={14} />
                API Offline
              </span>
            ) : (
              <span
                className={`status ${
                  isMock
                    ? "border-amber-700/70 bg-amber-950/40 text-amber-200"
                    : isHealthy
                      ? "border-emerald-700/70 bg-emerald-950/40 text-emerald-300"
                      : ""
                }`}
              >
                <CheckCircle2 size={14} />
                {isMock ? "Local Mock Adapter" : "Control Plane Connected"}
              </span>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1450px] px-5 py-6 md:px-8">{children}</main>

      <footer className="border-t border-slate-900 px-5 py-4 text-center text-xs text-slate-500">
        AutoRecover · Dependency-Aware Autonomous Recovery Control Plane
      </footer>
    </div>
  );
}
