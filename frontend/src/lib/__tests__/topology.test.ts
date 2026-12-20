import assert from "node:assert/strict";
import test from "node:test";

import {
  buildTopologyModel,
  TOPOLOGY_NODE_POSITIONS,
  WORKLOAD_SERVICE_IDS,
} from "../topology";
import type {
  DependencyGraphResponse,
  IncidentRecord,
  InventoryRoutingConfig,
  ServiceNode,
} from "../../types/control-plane";

function baseServices(): ServiceNode[] {
  return [
    { id: "order-service", name: "Order Service", type: "workload", health: "healthy" },
    { id: "inventory-router", name: "Inventory Router", type: "workload", health: "healthy" },
    { id: "inventory-a", name: "Inventory A", type: "workload", health: "healthy" },
    { id: "inventory-b", name: "Inventory B", type: "workload", health: "healthy" },
    { id: "payment-service", name: "Payment Service", type: "workload", health: "healthy" },
  ];
}

function baseGraph(): DependencyGraphResponse {
  return {
    nodes: baseServices(),
    edges: [
      { source: "order-service", target: "inventory-router", relationship: "depends_on" },
      {
        source: "inventory-router",
        target: "inventory-a",
        relationship: "routes_to",
        metadata: { active: true },
      },
      {
        source: "inventory-router",
        target: "inventory-b",
        relationship: "routes_to",
        metadata: { active: false },
      },
      { source: "order-service", target: "payment-service", relationship: "publishes_to" },
    ],
  };
}

function baseRouting(active: "inventory-a" | "inventory-b" = "inventory-a"): InventoryRoutingConfig {
  const standby = active === "inventory-a" ? "inventory-b" : "inventory-a";
  return {
    config_id: "inventory-routing",
    active_inventory: active,
    standby_inventory: standby,
    targets: {
      "inventory-a": {
        circuit_breaker_state: active === "inventory-a" ? "CLOSED" : "OPEN",
        failure_count: active === "inventory-a" ? 0 : 5,
      },
      "inventory-b": {
        circuit_breaker_state: "CLOSED",
        failure_count: 0,
      },
    },
    version: active === "inventory-a" ? 1 : 2,
  };
}

test("renders all six workload service nodes with fixed centralized coordinates", () => {
  const model = buildTopologyModel({
    graph: baseGraph(),
    services: baseServices(),
    routing: baseRouting("inventory-a"),
    incidents: [],
  });

  assert.equal(model.nodes.length, 6);
  assert.deepEqual(
    model.nodes.map((n) => n.id),
    [...WORKLOAD_SERVICE_IDS],
  );
  for (const node of model.nodes) {
    assert.deepEqual(node.position, TOPOLOGY_NODE_POSITIONS[node.id]);
    assert.equal(node.data.health, "healthy");
  }
});

test("distinguishes active vs inactive routing edges and updates after backend failover", () => {
  const beforeFailover = buildTopologyModel({
    graph: baseGraph(),
    services: baseServices(),
    routing: baseRouting("inventory-a"),
    incidents: [],
  });

  const edgeABefore = beforeFailover.edges.find((e) => e.id === "edge-router-inventory-a");
  const edgeBBefore = beforeFailover.edges.find((e) => e.id === "edge-router-inventory-b");
  assert.equal(edgeABefore?.data.isActiveRoute, true);
  assert.equal(edgeABefore?.animated, true);
  assert.equal(edgeBBefore?.data.isInactiveRoute, true);
  assert.equal(edgeBBefore?.animated, false);

  const afterFailover = buildTopologyModel({
    graph: baseGraph(),
    services: baseServices(),
    routing: baseRouting("inventory-b"),
    incidents: [],
  });

  const edgeAAfter = afterFailover.edges.find((e) => e.id === "edge-router-inventory-a");
  const edgeBAfter = afterFailover.edges.find((e) => e.id === "edge-router-inventory-b");
  assert.equal(edgeAAfter?.data.isInactiveRoute, true);
  assert.equal(edgeAAfter?.animated, false);
  assert.equal(edgeBAfter?.data.isActiveRoute, true);
  assert.equal(edgeBAfter?.animated, true);

  const invA = afterFailover.nodes.find((n) => n.id === "inventory-a");
  const invB = afterFailover.nodes.find((n) => n.id === "inventory-b");
  assert.equal(invA?.data.circuitBreakerState, "OPEN");
  assert.equal(invA?.data.health, "failed");
  assert.equal(invB?.data.isActiveInventory, true);
  assert.equal(invB?.data.health, "healthy");
});

test("highlights root service and backend blast radius during active incidents without affecting payment service", () => {
  const incident: IncidentRecord = {
    incident_id: "inc-001",
    root_service: "inventory-a",
    failure_type: "HIGH_LATENCY",
    severity: "HIGH",
    status: "RECOVERING",
    blast_radius: ["inventory-router", "order-service"],
    recovery_action_id: "act-001",
    retry_count: 1,
    detected_at: "2026-12-20T09:00:00Z",
    updated_at: "2026-12-20T09:01:00Z",
  };

  // Even while RECOVERING, routing edge stays on inventory-a until backend routing flips
  const model = buildTopologyModel({
    graph: baseGraph(),
    services: baseServices(),
    routing: baseRouting("inventory-a"),
    incidents: [incident],
  });

  const byId = new Map(model.nodes.map((n) => [n.id, n]));
  assert.equal(byId.get("inventory-a")?.data.isRootCause, true);
  assert.equal(byId.get("inventory-a")?.data.health, "recovering");
  assert.equal(byId.get("inventory-router")?.data.isBlastRadiusImpacted, true);
  assert.equal(byId.get("inventory-router")?.data.health, "recovering");
  assert.equal(byId.get("order-service")?.data.isBlastRadiusImpacted, true);
  assert.equal(byId.get("api-gateway")?.data.isBlastRadiusImpacted, true);
  assert.equal(byId.get("payment-service")?.data.isRootCause, false);
  assert.equal(byId.get("payment-service")?.data.isBlastRadiusImpacted, false);
  assert.equal(byId.get("payment-service")?.data.dimmed, true);

  const edgeRouterA = model.edges.find((e) => e.id === "edge-router-inventory-a");
  assert.equal(edgeRouterA?.data.isActiveRoute, true);
  assert.equal(edgeRouterA?.data.isImpactedPath, true);
});

test("handles incomplete or missing backend topology data gracefully", () => {
  const model = buildTopologyModel({
    graph: null,
    services: null,
    routing: null,
    incidents: null,
  });

  assert.equal(model.nodes.length, 6);
  for (const node of model.nodes) {
    assert.equal(node.data.health, "unknown");
    assert.equal(node.data.isActiveInventory, false);
  }
});
