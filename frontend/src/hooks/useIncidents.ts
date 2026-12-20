"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  fetchIncidentActions,
  fetchIncidentDetail,
  fetchIncidents,
  requestManualRecovery,
  type ListIncidentsParams,
} from "@/lib/api-client";
import { queryKeys } from "@/lib/query-keys";
import type { ManualRecoveryActionRequest } from "@/types/control-plane";

const POLL_INTERVAL_MS = 2000;

export function useIncidentsList(params: ListIncidentsParams) {
  return useQuery({
    queryKey: queryKeys.incidents(params as Record<string, unknown>),
    queryFn: () => fetchIncidents(params),
    refetchInterval: POLL_INTERVAL_MS,
  });
}

export function useIncidentInspection(incidentId: string | null) {
  const detailQuery = useQuery({
    queryKey: queryKeys.incidentDetail(incidentId ?? ""),
    queryFn: () => fetchIncidentDetail(incidentId as string),
    enabled: Boolean(incidentId),
    refetchInterval: incidentId ? POLL_INTERVAL_MS : false,
  });

  const actionsQuery = useQuery({
    queryKey: queryKeys.incidentActions(incidentId ?? ""),
    queryFn: () => fetchIncidentActions(incidentId as string, { limit: 20 }),
    enabled: Boolean(incidentId),
    refetchInterval: incidentId ? POLL_INTERVAL_MS : false,
  });

  return {
    detailQuery,
    actionsQuery,
  };
}

export function useManualRecoveryMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: ManualRecoveryActionRequest) => requestManualRecovery(payload),
    onSuccess: (_res, vars) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.incidents() });
      queryClient.invalidateQueries({ queryKey: queryKeys.incidentDetail(vars.incident_id) });
      queryClient.invalidateQueries({ queryKey: queryKeys.incidentActions(vars.incident_id) });
      queryClient.invalidateQueries({ queryKey: queryKeys.routing });
    },
  });
}
