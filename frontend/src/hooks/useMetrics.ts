"use client";

import { useQuery } from "@tanstack/react-query";

import { fetchMetrics } from "@/lib/api-client";
import { queryKeys } from "@/lib/query-keys";
import type { EvaluationMode } from "@/types/control-plane";

export function useMetrics(mode?: EvaluationMode) {
  return useQuery({
    queryKey: queryKeys.metrics({ mode }),
    queryFn: () => fetchMetrics({ mode }),
    refetchInterval: 2000,
  });
}
