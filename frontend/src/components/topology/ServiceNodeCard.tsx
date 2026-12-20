"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import { AlertOctagon, AlertTriangle, CheckCircle2, HelpCircle, RefreshCw } from "lucide-react";

import type { TopologyNodeData, VisualHealthState } from "@/lib/topology";

export type ServiceFlowNode = Node<TopologyNodeData, "serviceNode">;

const HEALTH_STYLES: Record<
  VisualHealthState,
  {
    border: string;
    bg: string;
    badgeBg: string;
    badgeText: string;
    label: string;
  }
> = {
  healthy: {
    border: "border-emerald-500/60",
    bg: "bg-slate-900/95",
    badgeBg: "bg-emerald-950/90 border-emerald-700/70",
    badgeText: "text-emerald-300",
    label: "HEALTHY",
  },
  degraded: {
    border: "border-amber-500/80",
    bg: "bg-amber-950/25",
    badgeBg: "bg-amber-950/90 border-amber-700/80",
    badgeText: "text-amber-300",
    label: "DEGRADED",
  },
  failed: {
    border: "border-red-500",
    bg: "bg-red-950/35",
    badgeBg: "bg-red-950/95 border-red-600/80",
    badgeText: "text-red-300",
    label: "FAILED",
  },
  recovering: {
    border: "border-sky-400",
    bg: "bg-sky-950/35",
    badgeBg: "bg-sky-950/95 border-sky-500/80",
    badgeText: "text-sky-300",
    label: "RECOVERING",
  },
  unknown: {
    border: "border-slate-600",
    bg: "bg-slate-900/80",
    badgeBg: "bg-slate-900 border-slate-700",
    badgeText: "text-slate-300",
    label: "UNKNOWN",
  },
};

function HealthIcon({ health }: { health: VisualHealthState }) {
  if (health === "healthy") return <CheckCircle2 size={13} className="text-emerald-400" />;
  if (health === "degraded") return <AlertTriangle size={13} className="text-amber-400" />;
  if (health === "failed") return <AlertOctagon size={13} className="text-red-400" />;
  if (health === "recovering") return <RefreshCw size={13} className="animate-spin text-sky-400" />;
  return <HelpCircle size={13} className="text-slate-400" />;
}

export function ServiceNodeCard({ data }: NodeProps<ServiceFlowNode>) {
  const style = HEALTH_STYLES[data.health];
  const ringClass = data.isRootCause
    ? "ring-2 ring-red-500/70 shadow-[0_0_22px_rgba(239,68,68,0.28)]"
    : data.isBlastRadiusImpacted
      ? "ring-2 ring-amber-400/60 shadow-[0_0_18px_rgba(245,158,11,0.22)]"
      : data.isActiveInventory
        ? "shadow-[0_0_16px_rgba(16,185,129,0.18)]"
        : "";

  return (
    <div
      data-testid={`topology-node-${data.serviceId}`}
      className={`min-w-[215px] rounded-xl border px-3.5 py-3 transition ${style.border} ${style.bg} ${ringClass} ${
        data.dimmed ? "opacity-55" : "opacity-100"
      }`}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!h-2.5 !w-2.5 !border-slate-800 !bg-slate-400"
      />

      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="text-sm font-semibold text-slate-100">{data.label}</div>
          <div className="text-[11px] text-slate-400">{data.role}</div>
        </div>
        <span
          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${style.badgeBg} ${style.badgeText}`}
        >
          <HealthIcon health={data.health} />
          {style.label}
        </span>
      </div>

      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
        {data.isActiveInventory ? (
          <span className="rounded border border-emerald-600/70 bg-emerald-950/70 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
            ACTIVE TARGET
          </span>
        ) : null}
        {data.isStandbyInventory ? (
          <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
            STANDBY
          </span>
        ) : null}
        {data.circuitBreakerState ? (
          <span
            className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${
              data.circuitBreakerState === "OPEN"
                ? "border-red-700/80 bg-red-950/70 text-red-300"
                : "border-slate-700 bg-slate-900 text-slate-300"
            }`}
          >
            CB: {data.circuitBreakerState}
          </span>
        ) : null}
        {data.isRootCause ? (
          <span className="rounded border border-red-600/80 bg-red-950/80 px-1.5 py-0.5 text-[10px] font-semibold text-red-200">
            ROOT CAUSE
          </span>
        ) : null}
        {data.isBlastRadiusImpacted ? (
          <span className="rounded border border-amber-600/80 bg-amber-950/80 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
            BLAST RADIUS
          </span>
        ) : null}
      </div>

      <Handle
        type="source"
        position={Position.Right}
        className="!h-2.5 !w-2.5 !border-slate-800 !bg-slate-400"
      />
    </div>
  );
}
