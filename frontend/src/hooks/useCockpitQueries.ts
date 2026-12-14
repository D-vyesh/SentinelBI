/**
 * Purpose:
 *   Shared TanStack Query hooks for data used by more than one cockpit surface,
 *   so every consumer reads the same cache entry (one request per key).
 */
import { useQuery } from "@tanstack/react-query";

import { fetchAnomalies, fetchHealth } from "@/lib/api";
import type { PersonaId } from "@/types/personas";

export function useApiHealth() {
  return useQuery({
    queryKey: ["system", "health"],
    queryFn: fetchHealth,
    refetchInterval: 30_000,
    retry: 1,
  });
}

export function useAnomalies(persona: PersonaId) {
  return useQuery({
    queryKey: ["anomalies", persona],
    queryFn: () => fetchAnomalies(persona),
    retry: 1,
  });
}
