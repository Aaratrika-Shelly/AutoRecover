"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  fetchSimulationStatus,
  startFlashSaleSimulation,
  stopFlashSaleSimulation,
} from "@/lib/api-client";
import { queryKeys } from "@/lib/query-keys";
import { isSimulationActive } from "@/lib/simulation-utils";
import type {
  StartSimulationRequest,
  StopSimulationRequest,
} from "@/types/control-plane";

export function useSimulation() {
  const queryClient = useQueryClient();

  const statusQuery = useQuery({
    queryKey: queryKeys.simulation,
    queryFn: () => fetchSimulationStatus(),
    refetchInterval: (query) =>
      isSimulationActive(query.state.data?.status) ? 2000 : 10000,
  });

  const startMutation = useMutation({
    mutationFn: (payload: StartSimulationRequest) => startFlashSaleSimulation(payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.simulation, updated);
      queryClient.invalidateQueries({ queryKey: queryKeys.metrics() });
    },
  });

  const stopMutation = useMutation({
    mutationFn: (payload: StopSimulationRequest) => stopFlashSaleSimulation(payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.simulation, updated);
      queryClient.invalidateQueries({ queryKey: queryKeys.metrics() });
    },
  });

  return {
    statusQuery,
    startMutation,
    stopMutation,
  };
}
