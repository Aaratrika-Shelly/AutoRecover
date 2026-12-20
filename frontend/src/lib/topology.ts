import type {
  CircuitBreakerState,
  DependencyGraphResponse,
  IncidentRecord,
  InventoryRoutingConfig,
  ServiceHealth,
  ServiceNode,
} from "../types/control-plane";

export type VisualHealthState =
  | "healthy"
  | "degraded"
  | "failed"
  | "recovering"
  | "unknown";

export const WORKLOAD_SERVICE_IDS = [
  "api-gateway",
  "order-service",
  "inventory-router",
  "inventory-a",
  "inventory-b",
  "payment-service",
] as const;

export type WorkloadServiceId = (typeof WORKLOAD_SERVICE_IDS)[number];

export interface NodeCoordinate {
  x: number;
  y: number;
}

/**
 * Centralized fixed coordinates for the six MVP workload nodes.
 * Deliberately hardcoded to keep topology deterministic across refreshes.
 */
export const TOPOLOGY_NODE_POSITIONS: Record<WorkloadServiceId, NodeCoordinate> = {
  "api-gateway": { x: 30, y: 170 },
  "order-service": { x: 280, y: 170 },
  "inventory-router": { x: 550, y: 90 },
  "inventory-a": { x: 830, y: 10 },
  "inventory-b": { x: 830, y: 190 },
  "payment-service": { x: 550, y: 300 },
};

const DEFAULT_SERVICE_METADATA: Record<
  WorkloadServiceId,
  { name: string; role: string }
> = {
  "api-gateway": { name: "API Gateway", role: "Public Workload Ingress" },
  "order-service": { name: "Order Service", role: "Checkout Orchestrator" },
  "inventory-router": { name: "Inventory Router", role: "Dynamic Routing Proxy" },
  "inventory-a": { name: "Inventory Service A", role: "Primary Inventory" },
  "inventory-b": { name: "Inventory Service B", role: "Warm Standby Inventory" },
  "payment-service": { name: "Payment Service", role: "Async SQS Processor" },
};

export interface TopologyNodeData extends Record<string, unknown> {
  serviceId: WorkloadServiceId;
  label: string;
  role: string;
  health: VisualHealthState;
  isActiveInventory: boolean;
  isStandbyInventory: boolean;
  circuitBreakerState: CircuitBreakerState | null;
  isRootCause: boolean;
  isBlastRadiusImpacted: boolean;
  activeIncidentId: string | null;
  dimmed: boolean;
}

export interface TopologyNodeView {
  id: WorkloadServiceId;
  type: "serviceNode";
  position: NodeCoordinate;
  data: TopologyNodeData;
}

export interface TopologyEdgeData extends Record<string, unknown> {
  relationship: "depends_on" | "routes_to" | "async";
  label: string;
  isActiveRoute: boolean;
  isInactiveRoute: boolean;
  isImpactedPath: boolean;
  dimmed: boolean;
}

export interface TopologyEdgeView {
  id: string;
  source: WorkloadServiceId;
  target: WorkloadServiceId;
  type: "routingEdge";
  animated: boolean;
  data: TopologyEdgeData;
}

export interface TopologyViewModel {
  nodes: TopologyNodeView[];
  edges: TopologyEdgeView[];
  activeInventory: string | null;
  standbyInventory: string | null;
  activeIncident: IncidentRecord | null;
  routingVersion: number | null;
}

const ACTIVE_INCIDENT_STATUSES = new Set([
  "DETECTED",
  "DIAGNOSING",
  "RECOVERING",
  "VERIFYING",
]);

function mapBackendHealth(health?: ServiceHealth | null): VisualHealthState {
  if (health === "healthy") return "healthy";
  if (health === "degraded") return "degraded";
  if (health === "unhealthy") return "failed";
  return "unknown";
}

function selectPrimaryActiveIncident(
  incidents: IncidentRecord[],
): IncidentRecord | null {
  const active = incidents.filter((inc) => ACTIVE_INCIDENT_STATUSES.has(inc.status));
  if (!active.length) {
    return null;
  }
  return [...active].sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0];
}

export function buildTopologyModel(input: {
  graph?: DependencyGraphResponse | null;
  services?: ServiceNode[] | null;
  routing?: InventoryRoutingConfig | null;
  incidents?: IncidentRecord[] | null;
}): TopologyViewModel {
  const graphNodes = input.graph?.nodes ?? [];
  const serviceList = input.services ?? [];
  const routing = input.routing ?? null;
  const activeIncident = selectPrimaryActiveIncident(input.incidents ?? []);

  const nodeMap = new Map<string, ServiceNode>();
  for (const node of graphNodes) {
    nodeMap.set(node.id, node);
  }
  for (const svc of serviceList) {
    nodeMap.set(svc.id, svc);
  }

  let activeInventory: string | null = routing?.active_inventory ?? null;
  let standbyInventory: string | null = routing?.standby_inventory ?? null;
  if (!activeInventory && input.graph?.edges) {
    const activeEdge = input.graph.edges.find(
      (edge) => edge.relationship === "routes_to" && edge.metadata?.active === true,
    );
    if (activeEdge) {
      activeInventory = activeEdge.target;
      standbyInventory = activeEdge.target === "inventory-a" ? "inventory-b" : "inventory-a";
    }
  }

  const impactedSet = new Set<string>(activeIncident?.blast_radius ?? []);
  if (
    activeIncident &&
    impactedSet.has("order-service") &&
    !impactedSet.has("api-gateway")
  ) {
    // API Gateway sits directly upstream of Order Service in the workload ingress path.
    impactedSet.add("api-gateway");
  }

  const isIncidentRecovering =
    activeIncident?.status === "RECOVERING" || activeIncident?.status === "VERIFYING";

  const nodes: TopologyNodeView[] = WORKLOAD_SERVICE_IDS.map((serviceId) => {
    const backendNode = nodeMap.get(serviceId);
    const defaults = DEFAULT_SERVICE_METADATA[serviceId];
    const targetBreaker = routing?.targets?.[serviceId]?.circuit_breaker_state ?? null;

    const isRootCause = activeIncident?.root_service === serviceId;
    const isBlastRadiusImpacted = !isRootCause && impactedSet.has(serviceId);

    let health: VisualHealthState = mapBackendHealth(backendNode?.health);
    if (serviceId === "api-gateway" && !backendNode) {
      const orderHealth = mapBackendHealth(nodeMap.get("order-service")?.health);
      health = orderHealth === "failed" ? "degraded" : orderHealth;
    }

    if (targetBreaker === "OPEN") {
      health = "failed";
    } else if (targetBreaker === "HALF_OPEN" && health === "healthy") {
      health = "degraded";
    }

    if (isRootCause) {
      health = isIncidentRecovering ? "recovering" : "failed";
    } else if (isBlastRadiusImpacted) {
      health = isIncidentRecovering ? "recovering" : "degraded";
    }

    const isActiveInventory = activeInventory === serviceId;
    const isStandbyInventory =
      standbyInventory === serviceId ||
      (activeInventory !== null &&
        (serviceId === "inventory-a" || serviceId === "inventory-b") &&
        activeInventory !== serviceId);

    let role = defaults.role;
    if (serviceId === "inventory-a" || serviceId === "inventory-b") {
      if (isActiveInventory) {
        role = "Active Inventory Target";
      } else if (isStandbyInventory) {
        role = "Standby Inventory Target";
      }
    }

    const dimmed =
      activeIncident !== null && !isRootCause && !isBlastRadiusImpacted && !isActiveInventory;

    return {
      id: serviceId,
      type: "serviceNode",
      position: TOPOLOGY_NODE_POSITIONS[serviceId],
      data: {
        serviceId,
        label: backendNode?.name ?? defaults.name,
        role,
        health,
        isActiveInventory,
        isStandbyInventory,
        circuitBreakerState: targetBreaker,
        isRootCause,
        isBlastRadiusImpacted,
        activeIncidentId: isRootCause || isBlastRadiusImpacted ? activeIncident?.incident_id ?? null : null,
        dimmed,
      },
    };
  });

  const isImpactedNode = (id: string) =>
    activeIncident !== null && (activeIncident.root_service === id || impactedSet.has(id));

  const isActiveInv = (target: WorkloadServiceId) =>
    activeInventory === target;

  const isInactiveInv = (target: WorkloadServiceId) =>
    activeInventory !== null && activeInventory !== target;

  const edges: TopologyEdgeView[] = [
    {
      id: "edge-apigw-order",
      source: "api-gateway",
      target: "order-service",
      type: "routingEdge",
      animated: true,
      data: {
        relationship: "depends_on",
        label: "HTTPS checkout",
        isActiveRoute: false,
        isInactiveRoute: false,
        isImpactedPath: isImpactedNode("api-gateway") && isImpactedNode("order-service"),
        dimmed: activeIncident !== null && !isImpactedNode("order-service"),
      },
    },
    {
      id: "edge-order-router",
      source: "order-service",
      target: "inventory-router",
      type: "routingEdge",
      animated: true,
      data: {
        relationship: "depends_on",
        label: "reserve / release",
        isActiveRoute: false,
        isInactiveRoute: false,
        isImpactedPath: isImpactedNode("order-service") && isImpactedNode("inventory-router"),
        dimmed: activeIncident !== null && !isImpactedNode("inventory-router"),
      },
    },
    {
      id: "edge-router-inventory-a",
      source: "inventory-router",
      target: "inventory-a",
      type: "routingEdge",
      animated: isActiveInv("inventory-a"),
      data: {
        relationship: "routes_to",
        label: isActiveInv("inventory-a")
          ? "ACTIVE ROUTE"
          : isInactiveInv("inventory-a")
            ? "STANDBY"
            : "routes_to",
        isActiveRoute: isActiveInv("inventory-a"),
        isInactiveRoute: isInactiveInv("inventory-a"),
        isImpactedPath: isImpactedNode("inventory-router") && isImpactedNode("inventory-a"),
        dimmed:
          activeIncident !== null &&
          !isActiveInv("inventory-a") &&
          !isImpactedNode("inventory-a"),
      },
    },
    {
      id: "edge-router-inventory-b",
      source: "inventory-router",
      target: "inventory-b",
      type: "routingEdge",
      animated: isActiveInv("inventory-b"),
      data: {
        relationship: "routes_to",
        label: isActiveInv("inventory-b")
          ? "ACTIVE ROUTE"
          : isInactiveInv("inventory-b")
            ? "STANDBY"
            : "routes_to",
        isActiveRoute: isActiveInv("inventory-b"),
        isInactiveRoute: isInactiveInv("inventory-b"),
        isImpactedPath: isImpactedNode("inventory-router") && isImpactedNode("inventory-b"),
        dimmed:
          activeIncident !== null &&
          !isActiveInv("inventory-b") &&
          !isImpactedNode("inventory-b"),
      },
    },
    {
      id: "edge-order-payment",
      source: "order-service",
      target: "payment-service",
      type: "routingEdge",
      animated: false,
      data: {
        relationship: "async",
        label: "async SQS",
        isActiveRoute: false,
        isInactiveRoute: false,
        isImpactedPath: isImpactedNode("payment-service"),
        dimmed: activeIncident !== null && !isImpactedNode("payment-service"),
      },
    },
  ];

  return {
    nodes,
    edges,
    activeInventory,
    standbyInventory,
    activeIncident,
    routingVersion: routing?.version ?? null,
  };
}
