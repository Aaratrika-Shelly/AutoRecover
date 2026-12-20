"use client";

import {
  BaseEdge,
  EdgeLabelRenderer,
  getBezierPath,
  type Edge,
  type EdgeProps,
} from "@xyflow/react";

import type { TopologyEdgeData } from "@/lib/topology";

export type RoutingFlowEdge = Edge<TopologyEdgeData, "routingEdge">;

export function RoutingEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  data,
}: EdgeProps<RoutingFlowEdge>) {
  const [edgePath, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  const isImpacted = Boolean(data?.isImpactedPath);
  const isActiveRoute = Boolean(data?.isActiveRoute);
  const isInactiveRoute = Boolean(data?.isInactiveRoute);
  const isAsync = data?.relationship === "async";

  let stroke = "#60a5fa";
  let strokeWidth = 2;
  let strokeDasharray: string | undefined;

  if (isImpacted) {
    stroke = "#ef4444";
    strokeWidth = 3;
  } else if (isActiveRoute) {
    stroke = "#10b981";
    strokeWidth = 3;
  } else if (isInactiveRoute) {
    stroke = "#475569";
    strokeWidth = 1.75;
    strokeDasharray = "6 5";
  } else if (isAsync) {
    stroke = "#818cf8";
    strokeWidth = 1.75;
    strokeDasharray = "4 4";
  }

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          stroke,
          strokeWidth,
          strokeDasharray,
          opacity: data?.dimmed ? 0.35 : 0.95,
        }}
      />
      {data?.label ? (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
              pointerEvents: "none",
            }}
            className={`rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${
              isImpacted
                ? "border-red-700/80 bg-red-950/90 text-red-200"
                : isActiveRoute
                  ? "border-emerald-700/80 bg-emerald-950/90 text-emerald-200"
                  : isInactiveRoute
                    ? "border-slate-700 bg-slate-900/90 text-slate-400"
                    : "border-slate-800 bg-slate-950/90 text-slate-300"
            }`}
          >
            {data.label}
          </div>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}
