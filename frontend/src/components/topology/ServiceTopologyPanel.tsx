"use client";

import { useMemo } from "react";
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  type EdgeTypes,
  type NodeTypes,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { AlertTriangle, Loader2, Network, RefreshCw } from "lucide-react";

import { RoutingEdge, type RoutingFlowEdge } from "@/components/topology/RoutingEdge";
import { ServiceNodeCard, type ServiceFlowNode } from "@/components/topology/ServiceNodeCard";
import { useTopology } from "@/hooks/useTopology";
import { ControlPlaneApiError } from "@/lib/api-client";

const NODE_TYPES: NodeTypes = {
  serviceNode: ServiceNodeCard,
};

const EDGE_TYPES: EdgeTypes = {
  routingEdge: RoutingEdge,
};

export function ServiceTopologyPanel() {
  const { model, isLoading, isFetching, error } = useTopology();

  const flowNodes = useMemo<ServiceFlowNode[]>(
    () => model.nodes.map((node) => ({ ...node })),
    [model.nodes],
  );
  const flowEdges = useMemo<RoutingFlowEdge[]>(
    () => model.edges.map((edge) => ({ ...edge })),
    [model.edges],
  );

  const errorText =
    error instanceof ControlPlaneApiError
      ? `${error.code}: ${error.message}`
      : error instanceof Error
        ? error.message
        : null;

  return (
    <section id="topology" className="panel overflow-hidden">
      <div className="panel-heading flex-wrap">
        <div>
          <h2 className="flex items-center gap-2">
            <Network size={16} className="text-blue-400" />
            Service Dependency Topology
          </h2>
          <p className="muted mt-1 text-xs">
            Live workload dependencies, active inventory routing target, and backend blast-radius impact.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {model.activeInventory ? (
            <span className="status border-emerald-700/70 bg-emerald-950/50 text-emerald-300">
              Active Route: <strong className="ml-1">{model.activeInventory}</strong>
              {model.routingVersion !== null ? ` (v${model.routingVersion})` : ""}
            </span>
          ) : (
            <span className="status">Active Route: Pending</span>
          )}

          <span className="status">
            <RefreshCw
              size={12}
              className={isFetching ? "animate-spin text-blue-400" : "text-slate-400"}
            />
            2s Polling
          </span>
        </div>
      </div>

      {errorText ? (
        <div
          role="alert"
          className="mx-5 mt-4 flex items-start gap-2 rounded-lg border border-red-800/70 bg-red-950/40 px-3.5 py-2.5 text-xs text-red-200"
        >
          <AlertTriangle size={15} className="mt-0.5 shrink-0 text-red-400" />
          <span>Unable to refresh topology from Control Plane API ({errorText}).</span>
        </div>
      ) : null}

      {model.activeIncident ? (
        <div className="mx-5 mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-700/70 bg-amber-950/30 px-4 py-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-2 text-amber-100">
            <AlertTriangle size={15} className="text-amber-400" />
            <span className="font-semibold">
              Active Incident {model.activeIncident.incident_id}
            </span>
            <span className="rounded bg-amber-900/60 px-2 py-0.5 text-[11px] font-medium">
              {model.activeIncident.status}
            </span>
            <span className="text-amber-200/90">
              Root: <code>{model.activeIncident.root_service}</code>
            </span>
            {model.activeIncident.blast_radius.length > 0 ? (
              <span className="text-amber-200/90">
                · Blast Radius:{" "}
                <code>{model.activeIncident.blast_radius.join(", ")}</code>
              </span>
            ) : null}
          </div>
        </div>
      ) : null}

      <div className="px-5 pt-3">
        <div className="flex flex-wrap items-center gap-4 text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" /> Healthy / Active Route
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-400" /> Degraded / Blast Radius
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-red-500" /> Failed / Root Cause
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-sky-400" /> Recovering / Verifying
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block w-4 border-t-2 border-dashed border-slate-500" /> Standby Route
          </span>
        </div>
      </div>

      <div className="relative h-[430px] w-full p-3">
        {isLoading ? (
          <div className="flex h-full items-center justify-center gap-2 text-sm text-slate-400">
            <Loader2 size={18} className="animate-spin text-blue-400" />
            Loading service topology...
          </div>
        ) : (
          <ReactFlow
            nodes={flowNodes}
            edges={flowEdges}
            nodeTypes={NODE_TYPES}
            edgeTypes={EDGE_TYPES}
            fitView
            fitViewOptions={{ padding: 0.2 }}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable={false}
            proOptions={{ hideAttribution: true }}
          >
            <Background color="#1e293b" gap={22} />
            <Controls showInteractive={false} />
            <MiniMap
              nodeColor={(node) => {
                const health = (node.data as { health?: string } | undefined)?.health;
                if (health === "failed") return "#ef4444";
                if (health === "degraded") return "#f59e0b";
                if (health === "recovering") return "#38bdf8";
                if (health === "healthy") return "#10b981";
                return "#64748b";
              }}
            />
          </ReactFlow>
        )}
      </div>
    </section>
  );
}
