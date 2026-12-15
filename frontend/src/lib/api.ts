/**
 * Purpose:
 *   Typed REST API client for SentinelBI backend endpoints.
 *
 * Responsibilities:
 *   - Attaches `x-sentinel-persona` to every `/api/v1/*` request.
 *   - Parses error payloads into structured `ApiError` instances so RBAC 403 and
 *     service 503 states are handled gracefully in the UI.
 */
import type {
  AnomaliesListResponse,
  AnomalyScanRequest,
  AnomalyScanResponse,
  AuditLedgerPage,
  AuditVerificationResult,
  GovernanceReport,
  HealthResponse,
  LineageDAG,
} from "@/types/api";
import type { PersonaId } from "@/types/personas";

export const API_BASE_URL: string = (
  import.meta.env.VITE_API_BASE_URL ?? ""
).replace(/\/+$/, "");

export function resolveApiUrl(path: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${API_BASE_URL}${normalizedPath}`;
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function parseErrorDetail(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as Record<string, unknown>;
    if (typeof body.detail === "string" && body.detail.trim()) {
      return body.detail;
    }
    if (typeof body.message === "string" && body.message.trim()) {
      return body.message;
    }
  } catch {
    // Fallback to HTTP status text when error body is not JSON.
  }
  return res.statusText || `HTTP ${res.status}`;
}

export function getBearerToken(): string | null {
  try {
    const token = window.sessionStorage.getItem("sentinelbi_bearer_token");
    return token && token.trim().length > 0 ? token.trim() : null;
  } catch {
    return null;
  }
}

async function apiFetchJson<T>(
  url: string,
  persona?: PersonaId,
  init?: RequestInit,
): Promise<T> {
  const headers = new Headers(init?.headers);
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  if (url.startsWith("/api/v1/")) {
    const bearer = getBearerToken();
    if (bearer && !headers.has("Authorization")) {
      headers.set("Authorization", `Bearer ${bearer}`);
    }
    if (persona) {
      headers.set("x-sentinel-persona", persona);
    }
  }

  const response = await fetch(resolveApiUrl(url), {
    ...init,
    headers,
  });

  if (!response.ok) {
    const detail = await parseErrorDetail(response);
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

export function fetchHealth(): Promise<HealthResponse> {
  return apiFetchJson<HealthResponse>("/health");
}

export function fetchAnomalies(
  persona: PersonaId,
): Promise<AnomaliesListResponse> {
  return apiFetchJson<AnomaliesListResponse>("/api/v1/anomalies", persona);
}

export function scanAnomalies(
  persona: PersonaId,
  payload: AnomalyScanRequest = {
    z_threshold: 3.0,
    window_days: 30,
    generate_narratives: false,
    persist: persona !== "Auditor_RO",
  },
): Promise<AnomalyScanResponse> {
  return apiFetchJson<AnomalyScanResponse>("/api/v1/anomalies/scan", persona, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchSemanticLint(
  persona: PersonaId,
  liveDb = false,
): Promise<GovernanceReport> {
  const params = new URLSearchParams();
  if (liveDb) {
    params.set("live_db", "true");
  }
  const qs = params.toString();
  return apiFetchJson<GovernanceReport>(
    `/api/v1/semantic/lint${qs ? `?${qs}` : ""}`,
    persona,
  );
}

export function fetchSemanticLineage(
  persona: PersonaId,
  metricName?: string,
): Promise<LineageDAG> {
  const params = new URLSearchParams();
  if (metricName && metricName !== "ALL") {
    params.set("metric", metricName);
  }
  const qs = params.toString();
  return apiFetchJson<LineageDAG>(
    `/api/v1/semantic/lineage${qs ? `?${qs}` : ""}`,
    persona,
  );
}

export async function downloadSemanticExport(
  persona: PersonaId,
  format: "markdown" | "json",
): Promise<void> {
  const exportHeaders: Record<string, string> = {
    "x-sentinel-persona": persona,
  };
  const bearer = getBearerToken();
  if (bearer) {
    exportHeaders.Authorization = `Bearer ${bearer}`;
  }
  const response = await fetch(
    resolveApiUrl(`/api/v1/semantic/export?format=${encodeURIComponent(format)}`),
    {
      headers: exportHeaders,
    },
  );
  if (!response.ok) {
    const detail = await parseErrorDetail(response);
    throw new ApiError(response.status, detail);
  }
  const blob = await response.blob();
  const ext = format === "markdown" ? "md" : "json";
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `sentinelbi-semantic-governance.${ext}`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export interface AuditLedgerQueryParams {
  limit?: number;
  offset?: number;
  personaFilter?: string;
  statusFilter?: string;
}

export function fetchAuditLedger(
  persona: PersonaId,
  params: AuditLedgerQueryParams = {},
): Promise<AuditLedgerPage> {
  const qs = new URLSearchParams();
  qs.set("limit", String(params.limit ?? 25));
  qs.set("offset", String(params.offset ?? 0));
  if (params.personaFilter && params.personaFilter !== "ALL") {
    qs.set("persona", params.personaFilter);
  }
  if (params.statusFilter && params.statusFilter !== "ALL") {
    qs.set("status", params.statusFilter);
  }
  return apiFetchJson<AuditLedgerPage>(
    `/api/v1/audit/ledger?${qs.toString()}`,
    persona,
  );
}

export function verifyAuditChain(
  persona: PersonaId,
): Promise<AuditVerificationResult> {
  return apiFetchJson<AuditVerificationResult>(
    "/api/v1/audit/verify",
    persona,
  );
}
