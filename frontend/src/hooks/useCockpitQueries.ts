/**
 * Purpose:
 *   Shared TanStack Query hooks for data used by more than one cockpit surface,
 *   so every consumer reads the same cache entry (one request per key).
 */
import { useQuery } from "@tanstack/react-query";

import {
  fetchAnomalies,
  fetchAuthStatus,
  fetchHealth,
  getBearerToken,
  shouldRetryQuery,
} from "@/lib/api";
import { useCockpitStore } from "@/stores/cockpitStore";
import type { PersonaId } from "@/types/personas";

export function useApiHealth() {
  return useQuery({
    queryKey: ["system", "health"],
    queryFn: fetchHealth,
    refetchInterval: 30_000,
    retry: 1,
  });
}

export function useAuthStatus() {
  return useQuery({
    queryKey: ["auth", "status"],
    queryFn: fetchAuthStatus,
    staleTime: 60_000,
    retry: 3,
    refetchInterval: (query) => (query.state.status === "error" ? 3_000 : false),
  });
}

export function useApiAuthReady(persona: PersonaId): {
  ready: boolean;
  authVersion: number;
} {
  const authStatus = useAuthStatus();
  const authVersion = useCockpitStore((s) => s.authVersion);
  const authRequired = authStatus.data?.auth_required ?? false;
  const hasToken = Boolean(getBearerToken(persona));
  return {
    ready: authStatus.isSuccess && (!authRequired || hasToken),
    authVersion,
  };
}

export function useAnomalies(persona: PersonaId) {
  const { ready, authVersion } = useApiAuthReady(persona);

  return useQuery({
    queryKey: ["anomalies", persona, authVersion],
    queryFn: () => fetchAnomalies(persona),
    enabled: ready,
    retry: shouldRetryQuery,
  });
}
