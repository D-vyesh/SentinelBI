/**
 * Purpose:
 *   Tamper-Evident Audit Ledger & Cryptographic Hash-Chain Verification tab.
 *
 * Responsibilities:
 *   - Enforces graceful RBAC 403 handling for regional personas (`APAC_Manager`,
 *     `EMEA_Analyst`) with one-click persona switching to `Auditor_RO` or `Global_VP`.
 *   - Provides filterable (`persona`, `status`), paginated `audit.query_ledger` rows
 *     with expandable SQL + `prev_hash`/`entry_hash` provenance.
 *   - Invokes `GET /api/v1/audit/verify` to display cryptographic chain integrity.
 */
import { Fragment, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  FileLock2,
  Loader2,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ApiError, fetchAuditLedger, verifyAuditChain } from "@/lib/api";
import { useCockpitStore } from "@/stores/cockpitStore";
import { PERSONAS, getPersonaDefinition } from "@/types/personas";
import type { AuditVerificationResult } from "@/types/api";

const PAGE_SIZE = 20;

function statusVariant(
  status: string,
): "success" | "destructive" | "info" | "warning" | "outline" {
  switch (status.toUpperCase()) {
    case "ALLOWED":
      return "success";
    case "BLOCKED":
      return "destructive";
    case "CACHED":
      return "info";
    case "ERROR":
      return "warning";
    default:
      return "outline";
  }
}

export function AuditLedgerTab(): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const setActivePersona = useCockpitStore((s) => s.setActivePersona);
  const personaMeta = getPersonaDefinition(activePersona);

  const [personaFilter, setPersonaFilter] = useState<string>("ALL");
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [offset, setOffset] = useState<number>(0);
  const [expandedSeqId, setExpandedSeqId] = useState<number | null>(null);
  const [verifyResult, setVerifyResult] =
    useState<AuditVerificationResult | null>(null);

  const ledgerQuery = useQuery({
    queryKey: [
      "audit",
      "ledger",
      activePersona,
      personaFilter,
      statusFilter,
      offset,
    ],
    enabled: personaMeta.canViewAuditLedger,
    queryFn: () =>
      fetchAuditLedger(activePersona, {
        limit: PAGE_SIZE,
        offset,
        personaFilter,
        statusFilter,
      }),
    retry: (failureCount, error) => {
      if (error instanceof ApiError && error.status === 403) return false;
      return failureCount < 1;
    },
  });

  const verifyMutation = useMutation({
    mutationFn: () => verifyAuditChain(activePersona),
    onSuccess: (res) => {
      setVerifyResult(res);
    },
  });

  const isForbidden =
    !personaMeta.canViewAuditLedger ||
    (ledgerQuery.error instanceof ApiError && ledgerQuery.error.status === 403);

  if (isForbidden) {
    return (
      <Card className="border-amber-200 bg-amber-50/30">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base text-amber-950">
            <ShieldAlert
              className="h-5 w-5 text-amber-700"
              aria-hidden="true"
            />
            RBAC Restriction: Audit Ledger Access Denied (HTTP 403)
          </CardTitle>
          <CardDescription className="text-xs text-amber-900">
            Active persona{" "}
            <span className="font-mono font-semibold">{activePersona}</span> (
            {personaMeta.role}) is not cleared to inspect global{" "}
            <code>audit.query_ledger</code> provenance or trigger cryptographic
            chain verification.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center gap-3">
          <Button
            type="button"
            onClick={() => {
              setVerifyResult(null);
              setActivePersona("Auditor_RO");
            }}
          >
            Switch to Auditor_RO
          </Button>
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              setVerifyResult(null);
              setActivePersona("Global_VP");
            }}
          >
            Switch to Global_VP [PII: Yes]
          </Button>
        </CardContent>
      </Card>
    );
  }

  const pageData = ledgerQuery.data;
  const total = pageData?.total ?? 0;
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-6">
      {/* Header & Verification Trigger */}
      <Card>
        <CardHeader>
          <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
            <div className="space-y-1">
              <CardTitle className="flex items-center gap-2 text-lg">
                <FileLock2
                  className="h-5 w-5 text-primary"
                  aria-hidden="true"
                />
                Tamper-Evident Audit Ledger
              </CardTitle>
              <CardDescription>
                Append-only <code>audit.query_ledger</code> chained with
                HMAC-SHA256 digests. Every allowed, cached, and firewall-blocked
                query is cryptographically sealed.
              </CardDescription>
            </div>

            <Button
              type="button"
              onClick={() => verifyMutation.mutate()}
              disabled={verifyMutation.isPending}
            >
              {verifyMutation.isPending ? (
                <Loader2
                  className="h-4 w-4 animate-spin"
                  aria-hidden="true"
                />
              ) : (
                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
              )}
              {verifyMutation.isPending
                ? "Verifying Chain..."
                : "Verify Hash Chain"}
            </Button>
          </div>
        </CardHeader>

        {/* Verification Result Banner */}
        {(verifyResult || verifyMutation.isError) && (
          <CardContent className="pt-0">
            {verifyMutation.isError ? (
              <div
                role="alert"
                className="rounded-md border border-rose-200 bg-rose-50 p-3.5 text-xs text-rose-900"
              >
                Verification request failed:{" "}
                {verifyMutation.error instanceof Error
                  ? verifyMutation.error.message
                  : "Unable to verify audit hash chain."}
              </div>
            ) : (
              verifyResult && (
                <div
                  role="status"
                  className={
                    verifyResult.valid
                      ? "flex flex-col gap-2 rounded-md border border-emerald-200 bg-emerald-50/70 p-4 text-xs text-emerald-950 sm:flex-row sm:items-center sm:justify-between"
                      : "flex flex-col gap-2 rounded-md border border-rose-300 bg-rose-50 p-4 text-xs text-rose-950 sm:flex-row sm:items-center sm:justify-between"
                  }
                >
                  <div className="flex items-start gap-2.5">
                    {verifyResult.valid ? (
                      <CheckCircle2
                        className="mt-0.5 h-4 w-4 shrink-0 text-emerald-700"
                        aria-hidden="true"
                      />
                    ) : (
                      <ShieldAlert
                        className="mt-0.5 h-4 w-4 shrink-0 text-rose-700"
                        aria-hidden="true"
                      />
                    )}
                    <div className="space-y-1">
                      <p className="font-semibold">
                        {verifyResult.valid
                          ? "HASH CHAIN VALID — Zero Tampering Detected"
                          : `TAMPER DETECTED at seq_id #${verifyResult.broken_seq_id ?? "unknown"}`}
                      </p>
                      <p className="font-mono text-[11px]">
                        Checked rows: {verifyResult.checked_rows} · Head hash:{" "}
                        {verifyResult.head_hash}
                      </p>
                      {verifyResult.reason && (
                        <p className="text-rose-800">{verifyResult.reason}</p>
                      )}
                    </div>
                  </div>
                  <Badge variant={verifyResult.valid ? "success" : "destructive"}>
                    {verifyResult.valid ? "VALID" : "TAMPER DETECTED"}
                  </Badge>
                </div>
              )
            )}
          </CardContent>
        )}
      </Card>

      {/* Filters & Table */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <label
                htmlFor="audit-persona-filter"
                className="text-xs font-medium text-muted-foreground"
              >
                Persona
              </label>
              <select
                id="audit-persona-filter"
                value={personaFilter}
                onChange={(e) => {
                  setPersonaFilter(e.target.value);
                  setOffset(0);
                }}
                className="h-8 rounded-md border border-border bg-background px-2.5 text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <option value="ALL">All Personas</option>
                {PERSONAS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.id}
                  </option>
                ))}
              </select>

              <label
                htmlFor="audit-status-filter"
                className="ml-2 text-xs font-medium text-muted-foreground"
              >
                Status
              </label>
              <select
                id="audit-status-filter"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setOffset(0);
                }}
                className="h-8 rounded-md border border-border bg-background px-2.5 text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <option value="ALL">All Statuses</option>
                <option value="ALLOWED">ALLOWED</option>
                <option value="CACHED">CACHED</option>
                <option value="BLOCKED">BLOCKED</option>
                <option value="ERROR">ERROR</option>
              </select>
            </div>

            <p className="text-xs text-muted-foreground">
              Total ledger records: {total.toLocaleString()}
            </p>
          </div>
        </CardHeader>

        <CardContent className="space-y-4">
          {ledgerQuery.isPending ? (
            <div className="h-64 animate-pulse rounded-md bg-muted" />
          ) : ledgerQuery.isError ? (
            <div className="rounded-md border border-rose-200 bg-rose-50 p-4 text-sm text-rose-900">
              Failed to load audit ledger:{" "}
              {ledgerQuery.error instanceof Error
                ? ledgerQuery.error.message
                : "API unavailable."}
            </div>
          ) : !pageData || pageData.items.length === 0 ? (
            <div className="rounded-md border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
              No audit ledger rows match the current filter criteria.
            </div>
          ) : (
            <div className="overflow-x-auto rounded-md border border-border">
              <table className="w-full border-collapse text-left text-xs">
                <thead className="bg-muted/70 text-muted-foreground">
                  <tr>
                    <th className="border-b border-border px-3 py-2 font-semibold">
                      Seq
                    </th>
                    <th className="border-b border-border px-3 py-2 font-semibold">
                      Timestamp (UTC)
                    </th>
                    <th className="border-b border-border px-3 py-2 font-semibold">
                      Persona / Scope
                    </th>
                    <th className="border-b border-border px-3 py-2 font-semibold">
                      Status
                    </th>
                    <th className="border-b border-border px-3 py-2 font-semibold">
                      Rows / Subplans
                    </th>
                    <th className="border-b border-border px-3 py-2 font-semibold">
                      Entry Hash
                    </th>
                    <th className="border-b border-border px-3 py-2 font-semibold">
                      Details
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border bg-card">
                  {pageData.items.map((row) => {
                    const isExpanded = expandedSeqId === row.seq_id;
                    return (
                      <Fragment key={row.seq_id}>
                        <tr className="hover:bg-muted/30">
                          <td className="px-3 py-2.5 font-mono font-semibold text-foreground">
                            #{row.seq_id}
                          </td>
                          <td className="px-3 py-2.5 font-mono whitespace-nowrap text-muted-foreground">
                            {new Date(row.event_ts_utc).toLocaleString()}
                          </td>
                          <td className="px-3 py-2.5">
                            <div className="font-mono font-medium text-foreground">
                              {row.persona}
                            </div>
                            <div className="text-[11px] text-muted-foreground">
                              {row.allowed_regions} ·{" "}
                              {row.pii_cleared ? "PII: Yes" : "PII: Masked"}
                            </div>
                          </td>
                          <td className="px-3 py-2.5">
                            <Badge variant={statusVariant(row.status)}>
                              {row.status}
                            </Badge>
                          </td>
                          <td className="px-3 py-2.5 font-mono text-foreground">
                            {row.row_count} rows · {row.subplans_removed} pruned
                          </td>
                          <td className="px-3 py-2.5 font-mono text-[11px] text-muted-foreground">
                            {row.entry_hash.slice(0, 14)}…
                          </td>
                          <td className="px-3 py-2.5">
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              aria-expanded={isExpanded}
                              onClick={() =>
                                setExpandedSeqId(isExpanded ? null : row.seq_id)
                              }
                            >
                              {isExpanded ? (
                                <ChevronUp className="h-3.5 w-3.5" />
                              ) : (
                                <ChevronDown className="h-3.5 w-3.5" />
                              )}
                              Inspect
                            </Button>
                          </td>
                        </tr>
                        {isExpanded && (
                          <tr className="bg-muted/20">
                            <td colSpan={7} className="space-y-3 px-4 py-3">
                              <div className="grid gap-2 font-mono text-[11px] md:grid-cols-2">
                                <div className="rounded-md border border-border bg-card p-2">
                                  <span className="text-muted-foreground">
                                    prev_hash:{" "}
                                  </span>
                                  <span className="break-all text-foreground">
                                    {row.prev_hash}
                                  </span>
                                </div>
                                <div className="rounded-md border border-border bg-card p-2">
                                  <span className="text-muted-foreground">
                                    entry_hash:{" "}
                                  </span>
                                  <span className="break-all text-foreground">
                                    {row.entry_hash}
                                  </span>
                                </div>
                              </div>
                              <div>
                                <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                                  Executed SQL / Payload
                                </p>
                                <pre className="max-h-44 overflow-auto rounded-md border border-border bg-slate-950 p-3 font-mono text-[11px] text-slate-100">
                                  {row.executed_sql || "-- (none)"}
                                </pre>
                              </div>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {totalPages > 1 && (
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>
                Page {currentPage} of {totalPages}
              </span>
              <div className="flex items-center gap-1.5">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  Prev
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={offset + PAGE_SIZE >= total}
                  onClick={() => setOffset((o) => o + PAGE_SIZE)}
                >
                  Next
                  <ChevronRight className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
