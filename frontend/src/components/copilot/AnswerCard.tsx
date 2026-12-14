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
  BarChart3,
  CircleStop,
  Code2,
  Cpu,
  Download,
  FileSpreadsheet,
  Fingerprint,
  ListTree,
  PanelRightOpen,
  Radio,
  Scissors,
  ShieldAlert,
  Stamp,
  Zap,
} from "lucide-react";

import {
  EChartRenderer,
  type EChartRendererHandle,
} from "@/components/charts/EChartRenderer";
import { SortableDataTable } from "@/components/copilot/SortableDataTable";
import { SqlDiffView } from "@/components/copilot/SqlDiffView";
import { StageStepper } from "@/components/copilot/StageStepper";
import { PersonaAvatar } from "@/components/layout/PersonaSwitcher";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { CopyButton } from "@/components/ui/copy-button";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  CHART_VIEW_OPTIONS,
  buildChartOptionForMode,
  exportRowsToCsv,
  extractKpiSummaries,
  inferChartMode,
  type ChartViewMode,
} from "@/lib/chartBuilder";
import { toSentenceCase } from "@/lib/severity";
import { cn, formatRegionList } from "@/lib/utils";
import type { CopilotTurn } from "@/stores/cockpitStore";
import { getPersonaDefinition } from "@/types/personas";
import { LANGGRAPH_STAGES, type StageStatus } from "@/types/sse";

interface AnswerCardProps {
  turn: CopilotTurn;
  onOpenSqlDrawer: (turnId: string) => void;
}

const STAGE_LABEL_BY_ID: Record<string, string> = Object.fromEntries(
  LANGGRAPH_STAGES.map((s) => [s.id, s.label]),
);

const TRACE_DOT: Record<StageStatus, string> = {
  completed: "bg-verdigris ring-verdigris-soft",
  running: "bg-info ring-info-soft",
  blocked: "bg-danger ring-danger-soft",
  pending: "bg-ink-4 ring-surface-sunken",
};

function PlaceholderPanel({
  children,
  isStreaming = false,
}: {
  children: React.ReactNode;
  isStreaming?: boolean;
}): React.ReactElement {
  return (
    <div className="flex items-center justify-center gap-2 rounded-xl border border-dashed border-line-strong/80 px-6 py-10 text-center text-[0.8125rem] text-ink-3">
      {isStreaming && (
        <span className="relative flex size-2" aria-hidden="true">
          <span className="absolute inline-flex size-full animate-ping rounded-full bg-verdigris/50 motion-reduce:hidden" />
          <span className="relative inline-flex size-2 rounded-full bg-verdigris" />
        </span>
      )}
      <span>{children}</span>
    </div>
  );
}

export function AnswerCard({
  turn,
  onOpenSqlDrawer,
}: AnswerCardProps): React.ReactElement {
  const chartRef = useRef<EChartRendererHandle | null>(null);
  const [userSelectedMode, setUserSelectedMode] =
    useState<ChartViewMode | null>(null);

  const persona = getPersonaDefinition(turn.persona);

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

  const isCanvasChart =
    activeViewMode !== "table" && activeViewMode !== "kpi_card";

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
    <Card
      className={cn(
        "overflow-hidden",
        turn.isStreaming && "ring-1 ring-verdigris/25",
      )}
    >
      {/* Question header */}
      <header className="flex flex-col gap-4 border-b border-line/80 bg-gradient-to-b from-surface-sunken/60 to-surface px-5 pt-5 pb-4 sm:flex-row sm:items-start sm:justify-between sm:px-6">
        <div className="min-w-0 space-y-2.5">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 text-xs text-ink-3">
            <span className="inline-flex items-center gap-1.5 font-medium text-ink-2">
              <PersonaAvatar persona={persona} size="sm" />
              {persona.displayName}
            </span>
            <span aria-hidden="true" className="text-line-strong">
              /
            </span>
            <time dateTime={turn.createdAt} className="tabular">
              {new Date(turn.createdAt).toLocaleTimeString()}
            </time>
            {turn.isStreaming && (
              <Badge variant="success" className="gap-1.5">
                <Radio className="animate-pulse" aria-hidden="true" />
                Streaming
              </Badge>
            )}
            {turn.cacheHit && (
              <Badge variant="info">
                <Zap aria-hidden="true" />
                Cache hit for your scope
              </Badge>
            )}
            {turn.aborted && !turn.isStreaming && (
              <Badge variant="warning">
                <CircleStop aria-hidden="true" />
                Stopped
              </Badge>
            )}
            {hasBlockedStage && (
              <Badge variant="destructive">
                <ShieldAlert aria-hidden="true" />
                Blocked by governance
              </Badge>
            )}
          </div>
          <h2 className="font-display text-[1.125rem] leading-snug font-semibold text-ink sm:text-[1.25rem]">
            {turn.prompt}
          </h2>
          {turn.requestId && (
            <p className="text-xs text-ink-4">
              Request{" "}
              <span className="font-mono text-[0.6875rem] text-ink-3">
                {turn.requestId}
              </span>
            </p>
          )}
        </div>
        {turn.sqlDiff && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => onOpenSqlDrawer(turn.id)}
            className="shrink-0 self-start"
          >
            <PanelRightOpen aria-hidden="true" />
            SQL &amp; FinOps diff
          </Button>
        )}
      </header>

      <div className="space-y-5 px-5 py-5 sm:px-6">
        {/* Live 7-node governed pipeline */}
        <StageStepper stages={turn.stages} isStreaming={turn.isStreaming} />

        {/* Stream error */}
        {turn.error && (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-xl border border-danger/20 bg-danger-soft/70 p-4"
          >
            <AlertOctagon
              className="mt-0.5 size-4 shrink-0 text-danger"
              aria-hidden="true"
            />
            <div className="min-w-0 space-y-1">
              <p className="text-sm font-semibold text-danger-ink">
                The query was blocked or failed
              </p>
              <p className="text-[0.8125rem] break-words text-danger-ink/85">
                {turn.error.message}
              </p>
              <p className="font-mono text-[0.6875rem] text-danger-ink/70">
                {turn.error.code}
              </p>
            </div>
          </div>
        )}

        {/* Executive narrative */}
        {(turn.narrative || turn.isStreaming) && (
          <section aria-label="Executive narrative" className="relative pl-4">
            <span
              className="absolute top-1 bottom-1 left-0 w-[3px] rounded-full bg-gradient-to-b from-[#22b3a6] to-verdigris/30"
              aria-hidden="true"
            />
            <p className="max-w-[76ch] text-[0.9375rem] leading-[1.7] whitespace-pre-wrap text-ink">
              {turn.narrative || (
                <span className="text-ink-3">Writing the summary…</span>
              )}
              {turn.isStreaming && (
                <span
                  className="ml-0.5 inline-block h-[1.1em] w-[2px] translate-y-[3px] animate-caret rounded-full bg-verdigris"
                  aria-hidden="true"
                />
              )}
            </p>
          </section>
        )}

        {/* Four inspectable transparency tabs */}
        <Tabs defaultValue="viz" className="w-full">
          <TabsList aria-label="Answer details">
            <TabsTrigger value="viz">
              <BarChart3 aria-hidden="true" />
              Visualization
            </TabsTrigger>
            <TabsTrigger value="sql">
              <Code2 aria-hidden="true" />
              SQL &amp; FinOps
            </TabsTrigger>
            <TabsTrigger value="trace">
              <ListTree aria-hidden="true" />
              Reasoning trace
            </TabsTrigger>
            <TabsTrigger value="audit">
              <Stamp aria-hidden="true" />
              Audit receipt
            </TabsTrigger>
          </TabsList>

          {/* Tab 1: Visualization / Table */}
          <TabsContent value="viz" className="space-y-4">
            {!turn.dataRows && !turn.chartSpec ? (
              <PlaceholderPanel isStreaming={turn.isStreaming}>
                {turn.isStreaming
                  ? "Waiting for results from the secured query…"
                  : "This run did not return a table or chart."}
              </PlaceholderPanel>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <SegmentedControl
                    ariaLabel="Visualization mode switcher"
                    size="sm"
                    value={activeViewMode}
                    onChange={(mode) => setUserSelectedMode(mode)}
                    options={CHART_VIEW_OPTIONS.map(({ mode, label }) => ({
                      value: mode,
                      label,
                    }))}
                  />

                  <div className="flex items-center gap-1.5">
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
                      <Download aria-hidden="true" />
                      PNG
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!turn.dataRows || turn.dataRows.rows.length === 0}
                      onClick={handleExportCsv}
                      title="Download result rows as CSV"
                    >
                      <FileSpreadsheet aria-hidden="true" />
                      CSV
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
                            className="rounded-xl border border-line/80 bg-gradient-to-b from-surface to-surface-sunken/70 p-4"
                          >
                            <p className="text-xs font-medium text-ink-3">
                              {kpi.label}
                            </p>
                            <p className="mt-1.5 font-display text-[1.75rem] leading-none font-semibold text-ink">
                              {kpi.value}
                            </p>
                            {kpi.contextLabel && (
                              <p className="mt-2 truncate text-xs text-ink-3">
                                {kpi.contextLabel}
                              </p>
                            )}
                          </div>
                        ))}
                      </div>
                    ) : (
                      <PlaceholderPanel>
                        No numeric fields are available for KPI cards.
                      </PlaceholderPanel>
                    )}
                    {turn.dataRows && turn.dataRows.rows.length > 1 && (
                      <SortableDataTable dataRows={turn.dataRows} pageSize={6} />
                    )}
                  </div>
                ) : (
                  <div className="rounded-xl border border-line/80 bg-surface p-2 sm:p-3">
                    <EChartRenderer
                      ref={chartRef}
                      option={chartOption}
                      height={340}
                      ariaLabel={
                        turn.chartSpec?.title ?? "SentinelBI analytical chart"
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
              <PlaceholderPanel isStreaming={turn.isStreaming}>
                {turn.isStreaming
                  ? "Waiting for the firewall to verify the SQL…"
                  : "No SQL was executed for this run."}
              </PlaceholderPanel>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="inline-flex items-center gap-2 rounded-lg border border-line bg-surface-sunken px-3 py-1.5 text-xs text-ink-2">
                      <Scissors className="size-3.5 text-ink-3" aria-hidden="true" />
                      Subplans removed
                      <strong className="font-semibold text-ink tabular">
                        {turn.sqlDiff.subplans_removed}
                      </strong>
                    </span>
                    <span className="inline-flex items-center gap-2 rounded-lg border border-verdigris/20 bg-verdigris-soft px-3 py-1.5 text-xs text-verdigris-ink">
                      <Cpu className="size-3.5" aria-hidden="true" />
                      Est. compute saved
                      <strong className="font-semibold tabular">
                        {turn.sqlDiff.estimated_cu_saved_pct.toFixed(1)}%
                      </strong>
                    </span>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => onOpenSqlDrawer(turn.id)}
                  >
                    <PanelRightOpen aria-hidden="true" />
                    Compare side by side
                  </Button>
                </div>
                <SqlDiffView
                  originalSql={turn.sqlDiff.original_sql}
                  optimizedSql={turn.sqlDiff.optimized_sql}
                />
              </>
            )}
          </TabsContent>

          {/* Tab 3: Reasoning Trace */}
          <TabsContent value="trace" className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={turn.cacheHit ? "info" : "secondary"}>
                <Zap aria-hidden="true" />
                {turn.cacheHit ? "Served from cache" : "Not cached"}
              </Badge>
              {turn.requestId && (
                <Badge variant="outline" className="font-mono text-[0.6875rem]">
                  request_id {turn.requestId}
                </Badge>
              )}
            </div>

            {turn.reasoningTrace.length === 0 ? (
              <PlaceholderPanel isStreaming={turn.isStreaming}>
                Waiting for the first pipeline event…
              </PlaceholderPanel>
            ) : (
              <ol className="relative space-y-0.5 before:absolute before:top-3 before:bottom-3 before:left-[0.6875rem] before:w-px before:bg-line">
                {turn.reasoningTrace.map((entry) => (
                  <li
                    key={entry.id}
                    className="relative flex flex-col gap-1 rounded-lg py-2 pr-2 pl-8 transition-colors hover:bg-surface-sunken/70 sm:flex-row sm:items-start sm:justify-between sm:gap-4"
                  >
                    <span
                      className={cn(
                        "absolute top-[0.8125rem] left-[0.4375rem] size-2.5 rounded-full ring-4",
                        TRACE_DOT[entry.status],
                      )}
                      aria-hidden="true"
                    />
                    <div className="min-w-0 space-y-0.5">
                      <p className="flex flex-wrap items-center gap-2 text-[0.8125rem]">
                        <span className="font-medium text-ink">
                          {STAGE_LABEL_BY_ID[entry.stage] ?? entry.stage}
                        </span>
                        <span className="text-xs text-ink-3">
                          {toSentenceCase(entry.status)}
                        </span>
                      </p>
                      {entry.detail && (
                        <p className="text-xs leading-relaxed text-ink-3">
                          {entry.detail}
                        </p>
                      )}
                    </div>
                    <time
                      dateTime={entry.timestamp}
                      className="shrink-0 text-[0.6875rem] text-ink-4 tabular"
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
              <PlaceholderPanel isStreaming={turn.isStreaming}>
                {turn.isStreaming
                  ? "Waiting for the HMAC-SHA256 audit receipt…"
                  : "No audit receipt was recorded for this run."}
              </PlaceholderPanel>
            ) : (
              <div className="relative overflow-hidden rounded-xl border border-brass/25 bg-gradient-to-br from-brass-soft/80 via-surface to-surface p-4 sm:p-5">
                <div className="flex items-start gap-3">
                  <span className="inline-flex size-10 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-[#d2a35a] to-[#9a6a22] text-white shadow-[inset_0_1px_0_rgb(255_255_255/0.35),0_4px_12px_-4px_rgb(154_106_34/0.6)]">
                    <Stamp className="size-[1.125rem]" aria-hidden="true" />
                  </span>
                  <div>
                    <p className="text-sm font-semibold text-ink">
                      Sealed in the tamper-evident ledger
                    </p>
                    <p className="text-xs text-ink-3">
                      This receipt proves the run was recorded under the
                      scope shown below.
                    </p>
                  </div>
                </div>

                <dl className="mt-4 grid gap-2.5 text-xs sm:grid-cols-2">
                  <div className="rounded-lg border border-line/80 bg-surface/90 px-3 py-2.5">
                    <dt className="text-ink-3">Entry ID</dt>
                    <dd className="mt-1 flex items-center justify-between gap-2">
                      <span className="truncate font-mono text-[0.75rem] text-ink">
                        {turn.auditReceipt.entry_id}
                      </span>
                      <CopyButton
                        value={turn.auditReceipt.entry_id}
                        label="Copy audit entry ID"
                      />
                    </dd>
                  </div>

                  <div className="rounded-lg border border-line/80 bg-surface/90 px-3 py-2.5">
                    <dt className="text-ink-3">Persona and RLS scope</dt>
                    <dd className="mt-1 flex min-h-8 flex-wrap items-center gap-1.5">
                      <span className="font-mono text-[0.75rem] text-ink">
                        {turn.auditReceipt.persona}
                      </span>
                      <Badge variant="outline">
                        {formatRegionList(turn.auditReceipt.allowed_regions)}
                      </Badge>
                    </dd>
                  </div>

                  <div className="rounded-lg border border-line/80 bg-surface/90 px-3 py-2.5 sm:col-span-2">
                    <dt className="flex items-center gap-1.5 text-ink-3">
                      <Fingerprint className="size-3.5" aria-hidden="true" />
                      HMAC-SHA256 digest
                    </dt>
                    <dd className="mt-1 flex items-start justify-between gap-2">
                      <span className="font-mono text-[0.75rem] leading-relaxed break-all text-ink">
                        {turn.auditReceipt.hmac_sha256}
                      </span>
                      <CopyButton
                        value={turn.auditReceipt.hmac_sha256}
                        label="Copy HMAC-SHA256 digest"
                      />
                    </dd>
                  </div>
                </dl>
              </div>
            )}
          </TabsContent>
        </Tabs>
      </div>
    </Card>
  );
}
