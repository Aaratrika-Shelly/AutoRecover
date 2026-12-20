"use client";

import { useQuery } from "@tanstack/react-query";

import { fetchHealth } from "@/lib/api-client";
import { queryKeys } from "@/lib/query-keys";

export function useControlPlaneHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: () => fetchHealth(),
    refetchInterval: 10000,
  });
}
