/**
 * Purpose:
 *   Inspectable BI Answer Card displaying live LangGraph stages, streamed executive
 *   narrative, and four mandatory transparency tabs:
 *   (1) Visualization / Table, (2) Verified SQL & FinOps Diff, (3) Reasoning Trace,
 *   and (4) Audit Hash Receipt.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertOctagon,
  Check,
  CheckCircle2,
  Code2,
  Copy,
  Download,
  FileSpreadsheet,
  Fingerprint,
  PanelRightOpen,
  Sparkles,
  Zap,
} from "lucide-react";

import {
  EChartRenderer,
  type EChartRendererHandle,
} from "@/components/charts/EChartRenderer";
import { SortableDataTable } from "@/components/copilot/SortableDataTable";
import { StageStepper } from "@/components/copilot/StageStepper";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  CHART_VIEW_OPTIONS,
  buildChartOptionForMode,
  computeSqlLineDiff,
  exportRowsToCsv,
  extractKpiSummaries,
  inferChartMode,
  type ChartViewMode,
} from "@/lib/chartBuilder";
import { cn } from "@/lib/utils";
import type { CopilotTurn } from "@/stores/cockpitStore";

interface AnswerCardProps {
  turn: CopilotTurn;
  onOpenSqlDrawer: (turnId: string) => void;
}

export function AnswerCard({
  turn,
  onOpenSqlDrawer,
}: AnswerCardProps): React.ReactElement {
  const chartRef = useRef<EChartRendererHandle | null>(null);
  const [userSelectedMode, setUserSelectedMode] =
    useState<ChartViewMode | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const inferredMode = useMemo(
    () => inferChartMode(turn.chartSpec, turn.dataRows),
    [turn.chartSpec, turn.dataRows],
  );
  const activeViewMode = userSelectedMode ?? inferredMode;

  useEffect(() => {
    setUserSelectedMode(null);
  }, [turn.id]);

  const chartOption = useMemo(
    () =>
      buildChartOptionForMode(activeViewMode, turn.chartSpec, turn.dataRows),
    [activeViewMode, turn.chartSpec, turn.dataRows],
  );

  const kpiCards = useMemo(
    () => extractKpiSummaries(turn.dataRows, turn.chartSpec),
    [turn.dataRows, turn.chartSpec],
  );

  const inlineDiffLines = useMemo(() => {
    if (!turn.sqlDiff) return [];
    return computeSqlLineDiff(
      turn.sqlDiff.original_sql,
      turn.sqlDiff.optimized_sql,
    );
  }, [turn.sqlDiff]);

  const isCanvasChart =
    activeViewMode !== "table" && activeViewMode !== "kpi_card";

  async function handleCopy(key: string, value: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(null), 1800);
    } catch {
      // Clipboard unavailable.
    }
  }

  function handleExportPng(): void {
    const dataUrl = chartRef.current?.getPngDataUrl();
    if (!dataUrl) return;
    const anchor = document.createElement("a");
    anchor.href = dataUrl;
    anchor.download = `sentinelbi-chart-${turn.id}.png`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  }

  function handleExportCsv(): void {
    if (!turn.dataRows) return;
    exportRowsToCsv(turn.dataRows, `sentinelbi-${turn.persona.toLowerCase()}`);
  }

  const hasBlockedStage = turn.stages.some((s) => s.status === "blocked");

  return (
    <Card className="overflow-hidden border-border">
      <CardHeader className="border-b border-border/70 bg-muted/20 pb-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="outline" className="font-mono text-[11px]">
                {turn.persona}
              </Badge>
              {turn.cacheHit && (
                <Badge variant="info" className="gap-1">
                  <Zap className="h-3 w-3" aria-hidden="true" />
                  RBAC Semantic Cache Hit
                </Badge>
              )}
              {turn.isStreaming && (
                <Badge variant="secondary">Streaming SSE...</Badge>
              )}
              {turn.aborted && !turn.isStreaming && (
                <Badge variant="warning">Stopped by User</Badge>
              )}
              {hasBlockedStage && (
                <Badge variant="destructive">Governance Blocked</Badge>
              )}
            </div>
            <CardTitle className="pt-1 text-base leading-snug text-foreground">
              {turn.prompt}
            </CardTitle>
            <CardDescription className="text-xs">
              {new Date(turn.createdAt).toLocaleTimeString()}
              {turn.requestId ? ` · Request ${turn.requestId}` : ""}
            </CardDescription>
          </div>
          {turn.sqlDiff && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onOpenSqlDrawer(turn.id)}
              className="shrink-0"
            >
              <PanelRightOpen className="h-3.5 w-3.5" aria-hidden="true" />
              SQL &amp; FinOps Diff
            </Button>
          )}
        </div>
      </CardHeader>

      <CardContent className="space-y-5 pt-5">
        {/* Live 7-Node LangGraph Stepper */}
        <StageStepper stages={turn.stages} isStreaming={turn.isStreaming} />

        {/* Stream Error Alert */}
        {turn.error && (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-md border border-rose-200 bg-rose-50 p-3.5 text-sm text-rose-900"
          >
            <AlertOctagon
              className="mt-0.5 h-4 w-4 shrink-0 text-rose-600"
              aria-hidden="true"
            />
            <div className="space-y-0.5">
              <p className="font-semibold">
                Query Blocked or Failed ({turn.error.code})
              </p>
              <p className="text-xs text-rose-800">{turn.error.message}</p>
            </div>
          </div>
        )}

        {/* Executive Narrative */}
        {(turn.narrative || turn.isStreaming) && (
          <section
            aria-label="Executive narrative"
            className="rounded-lg border border-border/80 bg-card p-4"
          >
            <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-primary">
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Executive Narrative</span>
            </div>
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-foreground">
              {turn.narrative || "Synthesizing governed insight..."}
              {turn.isStreaming && (
                <span
                  className="ml-1 inline-block h-3.5 w-1.5 animate-pulse bg-primary align-middle"
                  aria-hidden="true"
                />
              )}
            </p>
          </section>
        )}

        {/* 4 Mandatory Inspectable Tabs */}
        <Tabs defaultValue="viz" className="w-full">
          <TabsList className="h-auto w-full flex-wrap justify-start gap-1">
            <TabsTrigger value="viz">Visualization / Table</TabsTrigger>
            <TabsTrigger value="sql">
              Verified SQL &amp; FinOps Diff
            </TabsTrigger>
            <TabsTrigger value="trace">Reasoning Trace</TabsTrigger>
            <TabsTrigger value="audit">Audit Hash Receipt</TabsTrigger>
          </TabsList>

          {/* Tab 1: Visualization / Table */}
          <TabsContent value="viz" className="space-y-4">
            {!turn.dataRows && !turn.chartSpec ? (
              <div className="rounded-md border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
                {turn.isStreaming
                  ? "Awaiting RLS-scoped query results and chart specification..."
                  : "No tabular dataset or chart payload emitted for this turn."}
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 pb-3">
                  <div
                    className="flex flex-wrap items-center gap-1"
                    role="group"
                    aria-label="Visualization mode switcher"
                  >
                    {CHART_VIEW_OPTIONS.map(({ mode, label }) => {
                      const active = activeViewMode === mode;
                      return (
                        <button
                          key={mode}
                          type="button"
                          onClick={() => setUserSelectedMode(mode)}
                          aria-pressed={active}
                          className={cn(
                            "rounded-md border px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                            active
                              ? "border-primary bg-primary text-primary-foreground"
                              : "border-border bg-background text-muted-foreground hover:bg-muted hover:text-foreground",
                          )}
                        >
                          {label}
                        </button>
                      );
                    })}
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!isCanvasChart}
                      onClick={handleExportPng}
                      title={
                        isCanvasChart
                          ? "Download chart as high-DPI PNG"
                          : "Switch to a chart view (Bar, Line, Stacked, Scatter) to export PNG"
                      }
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      PNG Export
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!turn.dataRows || turn.dataRows.rows.length === 0}
                      onClick={handleExportCsv}
                    >
                      <FileSpreadsheet
                        className="h-3.5 w-3.5"
                        aria-hidden="true"
                      />
                      CSV Export
                    </Button>
                  </div>
                </div>

                {activeViewMode === "table" && turn.dataRows ? (
                  <SortableDataTable dataRows={turn.dataRows} />
                ) : activeViewMode === "kpi_card" ? (
                  <div className="space-y-4">
                    {kpiCards.length > 0 ? (
                      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                        {kpiCards.map((kpi) => (
                          <div
                            key={kpi.key}
                            className="rounded-lg border border-border bg-muted/20 p-4"
                          >
                            <p className="text-xs font-medium text-muted-foreground">
                              {kpi.label}
                            </p>
                            <p className="mt-1 font-mono text-2xl font-bold tracking-tight text-foreground">
                              {kpi.value}
                            </p>
                            {kpi.contextLabel && (
                              <p className="mt-1 text-[11px] text-muted-foreground">
                                {kpi.contextLabel}
                              </p>
                            )}
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="text-sm text-muted-foreground">
                        No numeric KPI fields available for card rendering.
                      </p>
                    )}
                    {turn.dataRows && turn.dataRows.rows.length > 1 && (
                      <SortableDataTable dataRows={turn.dataRows} pageSize={6} />
                    )}
                  </div>
                ) : (
                  <div className="rounded-lg border border-border bg-card p-3">
                    <EChartRenderer
                      ref={chartRef}
                      option={chartOption}
                      height={320}
                      ariaLabel={
                        turn.chartSpec?.title ??
                        "SentinelBI analytical chart"
                      }
                    />
                  </div>
                )}
              </>
            )}
          </TabsContent>

          {/* Tab 2: Verified SQL & FinOps Diff */}
          <TabsContent value="sql" className="space-y-3">
            {!turn.sqlDiff ? (
              <div className="rounded-md border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
                No SQL execution diff emitted for this turn.
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline" className="gap-1 font-mono">
                      <Code2 className="h-3 w-3" aria-hidden="true" />
                      Subplans Removed: {turn.sqlDiff.subplans_removed}
                    </Badge>
                    <Badge variant="success" className="font-mono">
                      Est. CU Saved:{" "}
                      {turn.sqlDiff.estimated_cu_saved_pct.toFixed(1)}%
                    </Badge>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => onOpenSqlDrawer(turn.id)}
                  >
                    <PanelRightOpen className="h-3.5 w-3.5" aria-hidden="true" />
                    Open Side-by-Side Drawer
                  </Button>
                </div>

                <div className="overflow-x-auto rounded-md border border-border bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-100">
                  {inlineDiffLines.map((line, idx) => (
                    <div
                      key={`${idx}-${line.kind}`}
                      className={cn(
                        "flex gap-2 rounded-xs px-2 py-0.5",
                        line.kind === "removed" &&
                          "bg-rose-950/70 text-rose-200",
                        line.kind === "added" &&
                          "bg-emerald-950/70 text-emerald-200",
                      )}
                    >
                      <span className="w-4 shrink-0 select-none opacity-75">
                        {line.kind === "removed"
                          ? "-"
                          : line.kind === "added"
                            ? "+"
                            : " "}
                      </span>
                      <span className="whitespace-pre">
                        {line.text || " "}
                      </span>
                    </div>
                  ))}
                </div>
              </>
            )}
          </TabsContent>

          {/* Tab 3: Reasoning Trace */}
          <TabsContent value="trace" className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <Badge variant={turn.cacheHit ? "info" : "outline"}>
                {turn.cacheHit ? "Cache Hit: True" : "Cache Hit: False"}
              </Badge>
              {turn.requestId && (
                <Badge variant="outline" className="font-mono">
                  request_id: {turn.requestId}
                </Badge>
              )}
            </div>

            {turn.reasoningTrace.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                Waiting for LangGraph stage transition events...
              </p>
            ) : (
              <ol className="divide-y divide-border rounded-md border border-border bg-card">
                {turn.reasoningTrace.map((entry) => (
                  <li
                    key={entry.id}
                    className="flex flex-col gap-1 px-3.5 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="flex items-center gap-2">
                      <Badge
                        variant={
                          entry.status === "completed"
                            ? "success"
                            : entry.status === "blocked"
                              ? "destructive"
                              : entry.status === "running"
                                ? "info"
                                : "outline"
                        }
                        className="capitalize"
                      >
                        {entry.status}
                      </Badge>
                      <span className="font-mono font-semibold text-foreground">
                        {entry.stage}
                      </span>
                      {entry.detail && (
                        <span className="text-muted-foreground">
                          — {entry.detail}
                        </span>
                      )}
                    </div>
                    <time
                      dateTime={entry.timestamp}
                      className="font-mono text-[11px] text-muted-foreground"
                    >
                      {new Date(entry.timestamp).toLocaleTimeString()}
                    </time>
                  </li>
                ))}
              </ol>
            )}
          </TabsContent>

          {/* Tab 4: Audit Hash Receipt */}
          <TabsContent value="audit">
            {!turn.auditReceipt ? (
              <div className="rounded-md border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
                {turn.isStreaming
                  ? "Awaiting cryptographic HMAC-SHA256 audit receipt..."
                  : "No audit receipt recorded for this turn."}
              </div>
            ) : (
              <div className="space-y-3 rounded-md border border-emerald-200 bg-emerald-50/40 p-4">
                <div className="flex items-center gap-2 text-xs font-semibold text-emerald-800">
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                  <span>Tamper-Evident Ledger Receipt Sealed</span>
                </div>
                <dl className="grid gap-3 text-xs sm:grid-cols-2">
                  <div className="rounded-md border border-border bg-card p-2.5">
                    <dt className="text-muted-foreground">Entry ID</dt>
                    <dd className="mt-1 flex items-center justify-between gap-2 font-mono text-foreground">
                      <span className="truncate">
                        {turn.auditReceipt.entry_id}
                      </span>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() =>
                          void handleCopy(
                            "entry_id",
                            turn.auditReceipt!.entry_id,
                          )
                        }
                        aria-label="Copy audit entry ID"
                      >
                        {copiedKey === "entry_id" ? (
                          <Check className="h-3.5 w-3.5 text-emerald-600" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                      </Button>
                    </dd>
                  </div>

                  <div className="rounded-md border border-border bg-card p-2.5">
                    <dt className="text-muted-foreground">
                      Persona &amp; RLS Scope
                    </dt>
                    <dd className="mt-1 flex flex-wrap items-center gap-1.5 font-mono text-foreground">
                      <span>{turn.auditReceipt.persona}</span>
                      <Badge variant="outline">
                        {turn.auditReceipt.allowed_regions}
                      </Badge>
                    </dd>
                  </div>

                  <div className="rounded-md border border-border bg-card p-2.5 sm:col-span-2">
                    <dt className="flex items-center gap-1 text-muted-foreground">
                      <Fingerprint className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>HMAC-SHA256 Digest</span>
                    </dt>
                    <dd className="mt-1 flex items-center justify-between gap-2 font-mono text-foreground">
                      <span className="break-all">
                        {turn.auditReceipt.hmac_sha256}
                      </span>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() =>
                          void handleCopy(
                            "hmac",
                            turn.auditReceipt!.hmac_sha256,
                          )
                        }
                        aria-label="Copy HMAC-SHA256 digest"
                      >
                        {copiedKey === "hmac" ? (
                          <Check className="h-3.5 w-3.5 text-emerald-600" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                      </Button>
                    </dd>
                  </div>
                </dl>
              </div>
            )}
          </TabsContent>
        </Tabs>
      </CardContent>
    </Card>
  );
}
