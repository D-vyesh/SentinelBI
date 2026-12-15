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
  ArrowDown,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FileLock2,
  Link2,
  Loader2,
  Lock,
  ScrollText,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";

import { PersonaAvatar } from "@/components/layout/PersonaSwitcher";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { CopyButton } from "@/components/ui/copy-button";
import { PageHeader } from "@/components/ui/page-header";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/state";
import { useApiAuthReady } from "@/hooks/useCockpitQueries";
import {
  ApiError,
  fetchAuditLedger,
  shouldRetryQuery,
  verifyAuditChain,
} from "@/lib/api";
import { ledgerStatusVariant, toSentenceCase } from "@/lib/severity";
import { cn, formatRegionList } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";
import { PERSONAS, getPersonaDefinition } from "@/types/personas";
import type { AuditLedgerRecord, AuditVerificationResult } from "@/types/api";
import type { PersonaId } from "@/types/personas";

const PAGE_SIZE = 20;

const STATUS_OPTIONS = ["ALLOWED", "CACHED", "BLOCKED", "ERROR"] as const;

type LedgerRow = AuditLedgerRecord;

function HashChain({ row }: { row: LedgerRow }): React.ReactElement {
  return (
    <div className="space-y-1.5" aria-label="Hash chain link">
      <div className="flex items-start gap-2 rounded-lg border border-line bg-surface px-3 py-2">
        <span className="w-[4.75rem] shrink-0 pt-px text-[0.6875rem] text-ink-3">
          prev_hash
        </span>
        <span className="min-w-0 flex-1 font-mono text-[0.6875rem] leading-relaxed break-all text-ink-2">
          {row.prev_hash}
        </span>
        <CopyButton value={row.prev_hash} label="Copy previous hash" className="-my-1" />
      </div>
      <div className="flex items-center gap-2 pl-8 text-[0.6875rem] text-ink-4">
        <ArrowDown className="size-3" aria-hidden="true" />
        <Link2 className="size-3" aria-hidden="true" />
        chained by HMAC-SHA256
      </div>
      <div className="flex items-start gap-2 rounded-lg border border-brass/25 bg-brass-soft/50 px-3 py-2">
        <span className="w-[4.75rem] shrink-0 pt-px text-[0.6875rem] text-brass-ink">
          entry_hash
        </span>
        <span className="min-w-0 flex-1 font-mono text-[0.6875rem] leading-relaxed break-all text-ink">
          {row.entry_hash}
        </span>
        <CopyButton value={row.entry_hash} label="Copy entry hash" className="-my-1" />
      </div>
    </div>
  );
}

function LedgerRowDetails({ row }: { row: LedgerRow }): React.ReactElement {
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
      <HashChain row={row} />
      <div className="min-w-0 space-y-1.5">
        <p className="text-xs font-medium text-ink-3">Executed SQL or payload</p>
        <pre
          className="scroll-thin max-h-52 overflow-auto rounded-xl bg-code p-3.5 font-mono text-[0.75rem] leading-relaxed break-words whitespace-pre-wrap text-[#c9d4df]"
          tabIndex={0}
        >
          {row.executed_sql || "-- (none)"}
        </pre>
      </div>
    </div>
  );
}

function RestrictedState({
  onSwitch,
}: {
  onSwitch: (persona: PersonaId) => void;
}): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const personaMeta = getPersonaDefinition(activePersona);
  // Read-only auditor first: it is the least-privileged persona with ledger access.
  const cleared = PERSONAS.filter((p) => p.canViewAuditLedger).sort(
    (a, b) => Number(b.id === "Auditor_RO") - Number(a.id === "Auditor_RO"),
  );

  return (
    <div className="space-y-6 lg:space-y-8">
      <PageHeader
        icon={FileLock2}
        title="Audit ledger"
        description="The tamper-evident record of every allowed, cached, and blocked query."
      />
      <Card className="relative overflow-hidden">
        <div
          className="pointer-events-none absolute -top-24 -right-24 size-72 rounded-full bg-[radial-gradient(circle,rgb(194_122_7/0.12),transparent_65%)]"
          aria-hidden="true"
        />
        <div className="relative flex flex-col gap-6 p-6 sm:p-8 md:flex-row md:items-start">
          <span className="inline-flex size-14 shrink-0 items-center justify-center rounded-2xl bg-warning-soft text-warning ring-1 ring-warning/25">
            <Lock className="size-6" aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1 space-y-5">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="font-display text-[1.25rem] font-semibold text-ink">
                  {personaMeta.displayName} can't open the audit ledger
                </h2>
                <Badge variant="warning">RBAC · HTTP 403</Badge>
              </div>
              <p className="max-w-[64ch] text-[0.875rem] leading-relaxed text-ink-3">
                The {personaMeta.roleLabel.toLowerCase()} role (
                <code className="text-[0.75rem] text-ink-2">{personaMeta.id}</code>)
                isn't cleared to inspect global{" "}
                <code className="text-[0.75rem] text-ink-2">audit.query_ledger</code>{" "}
                provenance or run cryptographic chain verification. Switch to a
                persona with audit access to continue.
              </p>
            </div>
            <div className="flex flex-col gap-2.5 sm:flex-row sm:flex-wrap">
              {cleared.map((p, idx) => (
                <Button
                  key={p.id}
                  type="button"
                  variant={idx === 0 ? "default" : "outline"}
                  size="lg"
                  onClick={() => onSwitch(p.id)}
                  className="justify-start gap-3 pl-2.5"
                >
                  <PersonaAvatar persona={p} size="sm" />
                  Switch to {p.displayName}
                </Button>
              ))}
            </div>
          </div>
        </div>
      </Card>
    </div>
  );
}

function VerificationBanner({
  result,
}: {
  result: AuditVerificationResult;
}): React.ReactElement {
  const valid = result.valid;
  return (
    <div
      role="status"
      className={cn(
        "relative overflow-hidden rounded-panel border p-5 sm:p-6",
        valid
          ? "border-verdigris/25 bg-gradient-to-br from-verdigris-soft via-surface to-surface"
          : "border-danger/30 bg-gradient-to-br from-danger-soft via-surface to-surface",
      )}
    >
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
        <span
          className={cn(
            "inline-flex size-12 shrink-0 items-center justify-center rounded-full text-white",
            valid
              ? "bg-gradient-to-br from-[#16a196] to-verdigris shadow-[0_0_0_6px_rgb(11_122_114/0.12)]"
              : "bg-danger shadow-[0_0_0_6px_rgb(194_51_77/0.12)]",
          )}
        >
          {valid ? (
            <ShieldCheck className="size-5" aria-hidden="true" />
          ) : (
            <ShieldAlert className="size-5" aria-hidden="true" />
          )}
        </span>
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <p
              className={cn(
                "font-display text-[1.125rem] font-semibold",
                valid ? "text-verdigris-ink" : "text-danger-ink",
              )}
            >
              {valid
                ? "Hash chain intact. No tampering detected."
                : `Tampering detected at seq_id #${result.broken_seq_id ?? "unknown"}`}
            </p>
            <Badge variant={valid ? "success" : "destructive"}>
              {valid ? "Valid" : "Tamper detected"}
            </Badge>
          </div>
          <p className="text-[0.8125rem] text-ink-2">
            Checked{" "}
            <strong className="font-semibold tabular">
              {result.checked_rows.toLocaleString()}
            </strong>{" "}
            {valid
              ? "rows from the first entry to the head."
              : "rows before the chain broke."}
          </p>
          <div className="flex min-w-0 items-center gap-2 rounded-lg border border-line bg-surface/80 px-3 py-1.5">
            <span className="shrink-0 text-[0.6875rem] text-ink-3">Head hash</span>
            <span className="min-w-0 flex-1 truncate font-mono text-[0.6875rem] text-ink">
              {result.head_hash}
            </span>
            {result.head_hash && (
              <CopyButton value={result.head_hash} label="Copy head hash" className="-my-1" />
            )}
          </div>
          {result.reason && (
            <p className="text-[0.8125rem] text-danger-ink">{result.reason}</p>
          )}
        </div>
      </div>
    </div>
  );
}

export function AuditLedgerTab(): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const setActivePersona = useCockpitStore((s) => s.setActivePersona);
  const personaMeta = getPersonaDefinition(activePersona);
  const { ready: apiReady, authVersion } = useApiAuthReady(activePersona);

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
      authVersion,
    ],
    enabled: personaMeta.canViewAuditLedger && apiReady,
    queryFn: () =>
      fetchAuditLedger(activePersona, {
        limit: PAGE_SIZE,
        offset,
        personaFilter,
        statusFilter,
      }),
    retry: shouldRetryQuery,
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
      <RestrictedState
        onSwitch={(persona) => {
          setVerifyResult(null);
          setActivePersona(persona);
        }}
      />
    );
  }

  const pageData = ledgerQuery.data;
  const total = pageData?.total ?? 0;
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  function toggleRow(seqId: number): void {
    setExpandedSeqId((current) => (current === seqId ? null : seqId));
  }

  return (
    <div className="space-y-6 lg:space-y-8">
      <PageHeader
        icon={FileLock2}
        title="Audit ledger"
        description={
          <>
            Append-only <code className="text-[0.8125rem] text-ink-2">audit.query_ledger</code>{" "}
            chained with HMAC-SHA256 digests. Every allowed, cached, and
            firewall-blocked query is sealed here.
          </>
        }
        actions={
          <Button
            type="button"
            onClick={() => verifyMutation.mutate()}
            disabled={verifyMutation.isPending}
          >
            {verifyMutation.isPending ? (
              <Loader2 className="animate-spin" aria-hidden="true" />
            ) : (
              <ShieldCheck aria-hidden="true" />
            )}
            {verifyMutation.isPending ? "Verifying chain…" : "Verify hash chain"}
          </Button>
        }
      />

      {verifyMutation.isError ? (
        <ErrorState
          title="Verification request failed"
          message={
            verifyMutation.error instanceof Error
              ? verifyMutation.error.message
              : "Unable to verify audit hash chain."
          }
          onRetry={() => verifyMutation.mutate()}
          isRetrying={verifyMutation.isPending}
        />
      ) : (
        verifyResult && <VerificationBanner result={verifyResult} />
      )}

      <Card className="overflow-hidden">
        {/* Filters */}
        <div className="flex flex-col gap-3 border-b border-line/80 px-5 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6">
          <div className="grid grid-cols-2 gap-2 sm:flex sm:items-center">
            <div className="flex min-w-0 flex-col gap-1 sm:flex-row sm:items-center sm:gap-2">
              <label
                htmlFor="audit-persona-filter"
                className="text-xs font-medium text-ink-3"
              >
                Persona
              </label>
              <Select
                value={personaFilter}
                onValueChange={(value) => {
                  setPersonaFilter(value);
                  setOffset(0);
                }}
              >
                <SelectTrigger id="audit-persona-filter" className="w-full sm:w-48">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">All personas</SelectItem>
                  {PERSONAS.map((p) => (
                    <SelectItem key={p.id} value={p.id}>
                      {p.id}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="flex min-w-0 flex-col gap-1 sm:ml-2 sm:flex-row sm:items-center sm:gap-2">
              <label
                htmlFor="audit-status-filter"
                className="text-xs font-medium text-ink-3"
              >
                Status
              </label>
              <Select
                value={statusFilter}
                onValueChange={(value) => {
                  setStatusFilter(value);
                  setOffset(0);
                }}
              >
                <SelectTrigger id="audit-status-filter" className="w-full sm:w-40">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">All statuses</SelectItem>
                  {STATUS_OPTIONS.map((status) => (
                    <SelectItem key={status} value={status}>
                      {toSentenceCase(status)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <p className="text-xs text-ink-3">
            <strong className="font-semibold text-ink tabular">
              {total.toLocaleString()}
            </strong>{" "}
            ledger records
          </p>
        </div>

        {/* Rows */}
        {ledgerQuery.isPending ? (
          <div className="space-y-2 p-5 sm:p-6">
            {Array.from({ length: 6 }, (_, i) => (
              <Skeleton key={i} className="h-11 rounded-lg" />
            ))}
          </div>
        ) : ledgerQuery.isError ? (
          <div className="p-5 sm:p-6">
            <ErrorState
              title="Couldn't load the audit ledger"
              message={
                ledgerQuery.error instanceof Error
                  ? ledgerQuery.error.message
                  : "API unavailable."
              }
              onRetry={() => void ledgerQuery.refetch()}
              isRetrying={ledgerQuery.isFetching}
            />
          </div>
        ) : !pageData || pageData.items.length === 0 ? (
          <div className="p-5 sm:p-6">
            <EmptyState
              icon={ScrollText}
              size="sm"
              title="No ledger records match these filters"
              description="Try a different persona or status."
              action={
                personaFilter !== "ALL" || statusFilter !== "ALL" ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setPersonaFilter("ALL");
                      setStatusFilter("ALL");
                      setOffset(0);
                    }}
                  >
                    Clear filters
                  </Button>
                ) : undefined
              }
            />
          </div>
        ) : (
          <>
            {/* ≥ xl: table (narrower widths, including tablets and lg with the rail, use cards) */}
            <div className="scroll-thin hidden overflow-x-auto xl:block">
              <table className="w-full border-collapse text-left text-[0.8125rem]">
                <thead className="bg-surface-sunken/80 text-xs text-ink-3">
                  <tr>
                    <th scope="col" className="border-b border-line px-5 py-2.5 font-medium sm:pl-6">
                      Seq
                    </th>
                    <th scope="col" className="border-b border-line px-4 py-2.5 font-medium">
                      Time
                    </th>
                    <th scope="col" className="border-b border-line px-4 py-2.5 font-medium">
                      Persona and scope
                    </th>
                    <th scope="col" className="border-b border-line px-4 py-2.5 font-medium">
                      Status
                    </th>
                    <th scope="col" className="border-b border-line px-4 py-2.5 text-right font-medium">
                      Rows
                    </th>
                    <th scope="col" className="border-b border-line px-4 py-2.5 text-right font-medium">
                      Pruned
                    </th>
                    <th scope="col" className="border-b border-line px-4 py-2.5 font-medium">
                      Entry hash
                    </th>
                    <th scope="col" className="border-b border-line px-5 py-2.5 sm:pr-6">
                      <span className="sr-only">Details</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {pageData.items.map((row) => {
                    const isExpanded = expandedSeqId === row.seq_id;
                    return (
                      <Fragment key={row.seq_id}>
                        <tr
                          className={cn(
                            "border-b border-line/70 transition-colors hover:bg-surface-sunken/60",
                            isExpanded && "bg-surface-sunken/60",
                          )}
                        >
                          <td className="px-5 py-3 font-semibold text-ink tabular sm:pl-6">
                            #{row.seq_id}
                          </td>
                          <td className="px-4 py-3 whitespace-nowrap text-ink-2 tabular">
                            {new Date(row.event_ts_utc).toLocaleString()}
                          </td>
                          <td className="px-4 py-3">
                            <div className="font-mono text-[0.75rem] font-medium text-ink">
                              {row.persona}
                            </div>
                            <div className="text-xs text-ink-3">
                              {formatRegionList(row.allowed_regions)} ·{" "}
                              {row.pii_cleared ? "PII visible" : "PII masked"}
                            </div>
                          </td>
                          <td className="px-4 py-3">
                            <Badge variant={ledgerStatusVariant(row.status)} dot>
                              {toSentenceCase(row.status)}
                            </Badge>
                          </td>
                          <td className="px-4 py-3 text-right text-ink tabular">
                            {row.row_count.toLocaleString()}
                          </td>
                          <td className="px-4 py-3 text-right text-ink tabular">
                            {row.subplans_removed}
                          </td>
                          <td className="px-4 py-3 font-mono text-[0.6875rem] text-ink-3">
                            {row.entry_hash.slice(0, 14)}…
                          </td>
                          <td className="px-5 py-3 text-right sm:pr-6">
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              aria-expanded={isExpanded}
                              onClick={() => toggleRow(row.seq_id)}
                            >
                              Inspect
                              <ChevronDown
                                className={cn(
                                  "transition-transform duration-200",
                                  isExpanded && "rotate-180",
                                )}
                                aria-hidden="true"
                              />
                            </Button>
                          </td>
                        </tr>
                        {isExpanded && (
                          <tr className="border-b border-line/70 bg-surface-sunken/60">
                            <td colSpan={8} className="px-5 pt-1 pb-5 sm:px-6">
                              <LedgerRowDetails row={row} />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* < xl: cards */}
            <ul className="divide-y divide-line/70 xl:hidden">
              {pageData.items.map((row) => {
                const isExpanded = expandedSeqId === row.seq_id;
                return (
                  <li key={row.seq_id} className={cn("px-5 py-4", isExpanded && "bg-surface-sunken/60")}>
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-ink tabular">#{row.seq_id}</span>
                          <Badge variant={ledgerStatusVariant(row.status)} dot>
                            {toSentenceCase(row.status)}
                          </Badge>
                        </div>
                        <p className="font-mono text-[0.75rem] text-ink">{row.persona}</p>
                        <p className="text-xs text-ink-3">
                          {formatRegionList(row.allowed_regions)} ·{" "}
                          {row.pii_cleared ? "PII visible" : "PII masked"}
                        </p>
                        <p className="text-xs text-ink-3 tabular">
                          {new Date(row.event_ts_utc).toLocaleString()} ·{" "}
                          {row.row_count.toLocaleString()} rows · {row.subplans_removed} pruned
                        </p>
                      </div>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        aria-expanded={isExpanded}
                        aria-label={`Inspect ledger entry ${row.seq_id}`}
                        onClick={() => toggleRow(row.seq_id)}
                      >
                        <ChevronDown
                          className={cn(
                            "transition-transform duration-200",
                            isExpanded && "rotate-180",
                          )}
                          aria-hidden="true"
                        />
                      </Button>
                    </div>
                    {isExpanded && (
                      <div className="mt-4">
                        <LedgerRowDetails row={row} />
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </>
        )}

        {totalPages > 1 && (
          <div className="flex items-center justify-between gap-3 border-t border-line/80 px-5 py-3.5 text-xs text-ink-3 sm:px-6">
            <span className="tabular">
              Page {currentPage} of {totalPages}
            </span>
            <div className="flex items-center gap-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={offset === 0}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                aria-label="Previous ledger page"
              >
                <ChevronLeft aria-hidden="true" />
                <span className="hidden sm:inline">Previous</span>
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
                aria-label="Next ledger page"
              >
                <span className="hidden sm:inline">Next</span>
                <ChevronRight aria-hidden="true" />
              </Button>
            </div>
          </div>
        )}
      </Card>

      <p className="flex items-center gap-2 text-xs text-ink-3">
        <CheckCircle2 className="size-3.5 text-verdigris" aria-hidden="true" />
        Ledger rows are append-only. Verification recomputes every digest from the
        first entry to the head.
      </p>
    </div>
  );
}
