"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import {
  fetchDependencyGraph,
  fetchIncidents,
  fetchInventoryRouting,
  fetchServices,
} from "@/lib/api-client";
import { queryKeys } from "@/lib/query-keys";
import { buildTopologyModel } from "@/lib/topology";

const POLL_INTERVAL_MS = 2000;

export function useTopology() {
  const graphQuery = useQuery({
    queryKey: queryKeys.dependencyGraph,
    queryFn: () => fetchDependencyGraph(),
    refetchInterval: POLL_INTERVAL_MS,
  });

  const servicesQuery = useQuery({
    queryKey: queryKeys.services,
    queryFn: () => fetchServices(),
    refetchInterval: POLL_INTERVAL_MS,
  });

  const routingQuery = useQuery({
    queryKey: queryKeys.routing,
    queryFn: () => fetchInventoryRouting(),
    refetchInterval: POLL_INTERVAL_MS,
  });

  const incidentsQuery = useQuery({
    queryKey: queryKeys.incidents({ scope: "topology-active" }),
    queryFn: () => fetchIncidents({ limit: 20 }),
    refetchInterval: POLL_INTERVAL_MS,
  });

  const model = useMemo(
    () =>
      buildTopologyModel({
        graph: graphQuery.data,
        services: servicesQuery.data?.services,
        routing: routingQuery.data,
        incidents: incidentsQuery.data?.incidents,
      }),
    [graphQuery.data, servicesQuery.data, routingQuery.data, incidentsQuery.data],
  );

  const isLoading =
    graphQuery.isLoading && servicesQuery.isLoading && routingQuery.isLoading;

  const error =
    graphQuery.error ?? servicesQuery.error ?? routingQuery.error ?? incidentsQuery.error ?? null;

  return {
    model,
    isLoading,
    isFetching:
      graphQuery.isFetching ||
      servicesQuery.isFetching ||
      routingQuery.isFetching ||
      incidentsQuery.isFetching,
    error,
  };
}
