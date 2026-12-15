/**
 * Purpose:
 *   CertyFAST Semantic Governance & Column-to-Metric Lineage Explorer tab.
 *
 * Responsibilities:
 *   - Displays overall health score, 5 category progress bars, model/measure/KPI
 *     counts, filterable lint findings with remediation steps, and MD/JSON exports.
 *   - Renders an interactive layered Apache ECharts `graph` DAG showing
 *     `physical_column -> intermediate -> measure -> metric` provenance plus compiled SQL.
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import type { EChartsOption } from "echarts";
import {
  CheckCircle2,
  Download,
  FileJson,
  GitBranch,
  Layers,
  Loader2,
  ShieldCheck,
  XCircle,
} from "lucide-react";

import { EChartRenderer } from "@/components/charts/EChartRenderer";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Inset,
} from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { SegmentedControl } from "@/components/ui/segmented-control";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/state";
import { useApiAuthReady } from "@/hooks/useCockpitQueries";
import { useElementWidth } from "@/hooks/useElementWidth";
import {
  downloadSemanticExport,
  fetchSemanticLineage,
  fetchSemanticLint,
  shouldRetryQuery,
} from "@/lib/api";
import { CHART_FONT_FAMILY, CHART_TOOLTIP_BASE } from "@/lib/chartBuilder";
import { severityAccent, severityBadgeVariant, toSentenceCase } from "@/lib/severity";
import { cn } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";
import type { GovernanceFinding, LineageDAG, LineageNode } from "@/types/api";

const CATEGORY_LABELS: Record<string, string> = {
  schema_drift: "Schema drift",
  join_fanout_safety: "Join fanout safety",
  unused_undocumented: "Unused & undocumented",
  formula_naming: "Formula & naming",
  lineage_completeness: "Lineage completeness",
};

/** Horizontal tier positions as a fraction of the layout width. */
const NODE_TIER_FRACTION: Record<LineageNode["node_type"], number> = {
  physical_column: 0,
  intermediate: 0.36,
  measure: 0.64,
  metric: 1,
};

/**
 * Node-type colors (validated all-pairs; tier position and labels are the primary
 * encoding, so color is secondary).
 */
const NODE_TYPE_COLORS: Record<LineageNode["node_type"], string> = {
  physical_column: "#3a64e0",
  intermediate: "#d65f9e",
  measure: "#e0a516",
  metric: "#0d8f84",
};

const NODE_TYPE_LABELS: ReadonlyArray<[LineageNode["node_type"], string]> = [
  ["physical_column", "Physical column"],
  ["intermediate", "Intermediate"],
  ["measure", "Measure"],
  ["metric", "Governed metric"],
];

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function lineageRowCount(dag: LineageDAG): number {
  const counts: Record<string, number> = {};
  for (const node of dag.nodes) {
    counts[node.node_type] = (counts[node.node_type] ?? 0) + 1;
  }
  return Math.max(1, ...Object.values(counts));
}

function lineageChartHeight(dag: LineageDAG): number {
  return Math.min(640, Math.max(380, lineageRowCount(dag) * 32 + 64));
}

/**
 * ECharts preserves the node-coordinate aspect ratio for `layout: "none"`, so tiers
 * are spread to match the container's aspect ratio (`aspect` = width / height).
 */
function buildLineageGraphOption(dag: LineageDAG, aspect: number): EChartsOption {
  const buckets: Record<LineageNode["node_type"], LineageNode[]> = {
    physical_column: [],
    intermediate: [],
    measure: [],
    metric: [],
  };

  for (const node of dag.nodes) {
    buckets[node.node_type].push(node);
  }

  const maxRows = Math.max(
    1,
    buckets.physical_column.length,
    buckets.intermediate.length,
    buckets.measure.length,
    buckets.metric.length,
  );
  const canvasHeight = Math.max(360, maxRows * 56);
  const layoutWidth = canvasHeight * Math.min(3.2, Math.max(0.9, aspect)) * 0.82;
  const isNarrow = aspect < 1.2;

  const positionedNodes = (
    Object.keys(buckets) as Array<LineageNode["node_type"]>
  ).flatMap((tier) => {
    const nodes = buckets[tier];
    const stepY = canvasHeight / (nodes.length + 1);
    return nodes.map((node, idx) => ({
      id: node.node_id,
      name: node.label,
      x: Math.round(NODE_TIER_FRACTION[tier] * layoutWidth),
      y: Math.round((idx + 1) * stepY),
      symbolSize: tier === "metric" ? 18 : 12,
      value: node.expression_sql || node.node_id,
      itemStyle: {
        color: NODE_TYPE_COLORS[tier],
        borderColor: "#ffffff",
        borderWidth: 2,
        shadowBlur: 6,
        shadowColor: "rgba(15,30,46,0.18)",
      },
      label: {
        show: true,
        position: tier === "metric" ? ("left" as const) : ("right" as const),
        fontSize: 11,
        fontFamily: CHART_FONT_FAMILY,
        color: "#3d4d5e",
        // A soft plate keeps labels legible where edges cross them on narrow screens.
        backgroundColor: "rgba(255,255,255,0.82)",
        padding: [1, 3],
        borderRadius: 3,
        formatter: () =>
          node.label.length > 28 ? `${node.label.slice(0, 26)}…` : node.label,
      },
      tooltip: {
        formatter: () => {
          const safeLabel = escapeHtml(node.label);
          const safeType = escapeHtml(node.node_type);
          const safeTable = node.table_name ? escapeHtml(node.table_name) : "";
          const safeCol = node.column_name ? escapeHtml(node.column_name) : "";
          const safeSql = node.expression_sql ? escapeHtml(node.expression_sql) : "";
          const tableInfo = safeTable
            ? `<br/><span style="color:#5f6f82">Source:</span> ${safeTable}${safeCol ? `.${safeCol}` : ""}`
            : "";
          const sqlInfo = safeSql
            ? `<br/><code style="font-size:11px;font-family:'JetBrains Mono Variable',monospace">${safeSql}</code>`
            : "";
          return `<strong>${safeLabel}</strong> <span style="color:#5f6f82">[${safeType}]</span>${tableInfo}${sqlInfo}`;
        },
      },
    }));
  });

  const links = dag.edges.map((edge) => ({
    source: edge.source,
    target: edge.target,
    tooltip: {
      formatter: () =>
        `${escapeHtml(edge.source)} &rarr; ${escapeHtml(edge.target)} (${escapeHtml(edge.relation)})`,
    },
    lineStyle: {
      color: "#b9c5d0",
      curveness: 0.14,
      width: 1.25,
      opacity: isNarrow ? 0.6 : 0.9,
    },
  }));

  return {
    textStyle: { fontFamily: CHART_FONT_FAMILY },
    tooltip: { ...CHART_TOOLTIP_BASE, trigger: "item" },
    series: [
      {
        type: "graph",
        layout: "none",
        roam: true,
        // Keeps wheel/pinch zoom in a readable range instead of collapsing the DAG.
        scaleLimit: { min: 0.5, max: 4 },
        draggable: false,
        left: 16,
        right: 16,
        top: 32,
        bottom: 32,
        edgeSymbol: ["none", "arrow"],
        edgeSymbolSize: [4, 7],
        labelLayout: { hideOverlap: true },
        data: positionedNodes,
        links,
        emphasis: {
          focus: "adjacency",
          label: { color: "#0f1e2e", fontWeight: 600 },
          lineStyle: { width: 2.25, color: "#0b7a72" },
        },
        blur: { itemStyle: { opacity: 0.25 }, lineStyle: { opacity: 0.12 } },
      },
    ],
  };
}

function scoreTone(pct: number): { stroke: string; text: string } {
  if (pct >= 90) return { stroke: "var(--verdigris)", text: "text-verdigris-ink" };
  if (pct >= 70) return { stroke: "var(--warning)", text: "text-warning-ink" };
  return { stroke: "var(--danger)", text: "text-danger-ink" };
}

function HealthRing({
  score,
  max,
}: {
  score: number;
  max: number;
}): React.ReactElement {
  const pct = max > 0 ? Math.max(0, Math.min(100, (score / max) * 100)) : 0;
  const radius = 52;
  const circumference = 2 * Math.PI * radius;
  const tone = scoreTone(pct);
  return (
    <div
      className="relative size-36 shrink-0"
      role="img"
      aria-label={`CertyFAST health score ${score} out of ${max}`}
    >
      <svg viewBox="0 0 128 128" className="size-full -rotate-90">
        <circle
          cx="64"
          cy="64"
          r={radius}
          fill="none"
          style={{ stroke: "var(--surface-sunken)" }}
          strokeWidth="10"
        />
        <circle
          cx="64"
          cy="64"
          r={radius}
          fill="none"
          style={{ stroke: tone.stroke }}
          strokeWidth="10"
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - pct / 100)}
          className="transition-[stroke-dashoffset] duration-700 ease-out"
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="font-display text-[2.25rem] leading-none font-semibold text-ink tabular">
          {score}
        </span>
        <span className="mt-1 text-xs text-ink-3 tabular">of {max}</span>
      </div>
    </div>
  );
}

function FindingSeverityBadge({
  severity,
}: {
  severity: GovernanceFinding["severity"];
}): React.ReactElement {
  return (
    <Badge variant={severityBadgeVariant(severity)} dot>
      {toSentenceCase(severity)}
    </Badge>
  );
}

export function GovernanceLineageTab(): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const { ready: apiReady, authVersion } = useApiAuthReady(activePersona);
  const [selectedMetric, setSelectedMetric] = useState<string>("ALL");
  const [findingSeverity, setFindingSeverity] = useState<string>("ALL");
  const [exportError, setExportError] = useState<string | null>(null);
  const [isExporting, setIsExporting] = useState<"markdown" | "json" | null>(
    null,
  );

  const lintQuery = useQuery({
    queryKey: ["semantic", "lint", activePersona, authVersion],
    queryFn: () => fetchSemanticLint(activePersona, false),
    enabled: apiReady,
    retry: shouldRetryQuery,
  });

  const lineageQuery = useQuery({
    queryKey: ["semantic", "lineage", activePersona, selectedMetric, authVersion],
    queryFn: () => fetchSemanticLineage(activePersona, selectedMetric),
    enabled: apiReady,
    retry: shouldRetryQuery,
  });

  const report = lintQuery.data;
  const activeDag = lineageQuery.data ?? report?.lineage_dag ?? null;

  const metricNames = useMemo(() => {
    const keys = Object.keys(report?.lineage_dag.metrics ?? {});
    return keys.sort();
  }, [report]);

  const selectedMetricDetails = useMemo(() => {
    if (selectedMetric === "ALL" || !activeDag) return null;
    return activeDag.metrics[selectedMetric] ?? null;
  }, [activeDag, selectedMetric]);

  const [graphBoxRef, graphBoxWidth] = useElementWidth<HTMLDivElement>();
  const graphHeight = activeDag ? lineageChartHeight(activeDag) : 420;
  // Quantize the aspect so small resizes don't rebuild the option.
  const graphAspect =
    graphBoxWidth > 0 ? Math.round((graphBoxWidth / graphHeight) * 4) / 4 : 2.4;

  const graphOption = useMemo(() => {
    if (!activeDag) return null;
    return buildLineageGraphOption(activeDag, graphAspect);
  }, [activeDag, graphAspect]);

  const filteredFindings = useMemo(() => {
    const list = report?.findings ?? [];
    if (findingSeverity === "ALL") return list;
    return list.filter((f) => f.severity === findingSeverity);
  }, [findingSeverity, report]);

  async function handleExport(format: "markdown" | "json"): Promise<void> {
    setExportError(null);
    setIsExporting(format);
    try {
      await downloadSemanticExport(activePersona, format);
    } catch (err) {
      setExportError(
        err instanceof Error ? err.message : "Failed to export governance report.",
      );
    } finally {
      setIsExporting(null);
    }
  }

  return (
    <div className="space-y-6 lg:space-y-8">
      <PageHeader
        icon={ShieldCheck}
        title="Governance & lineage"
        description="CertyFAST lints the semantic layer for schema drift, join fanout, naming hygiene, and lineage gaps, and traces every governed metric back to its physical columns."
        actions={
          <>
            <Button
              type="button"
              variant="outline"
              disabled={isExporting !== null}
              onClick={() => void handleExport("markdown")}
            >
              {isExporting === "markdown" ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <Download aria-hidden="true" />
              )}
              {isExporting === "markdown" ? "Exporting…" : "Export Markdown"}
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={isExporting !== null}
              onClick={() => void handleExport("json")}
            >
              {isExporting === "json" ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <FileJson aria-hidden="true" />
              )}
              {isExporting === "json" ? "Exporting…" : "Export JSON"}
            </Button>
          </>
        }
      />

      {exportError && (
        <ErrorState title="Export failed" message={exportError} />
      )}

      {/* Scorecard */}
      {lintQuery.isPending ? (
        <Skeleton className="h-64 rounded-panel" />
      ) : lintQuery.isError || !report ? (
        <ErrorState
          title="Couldn't load the CertyFAST governance report"
          message={
            lintQuery.error instanceof Error
              ? lintQuery.error.message
              : "API unavailable."
          }
          onRetry={() => void lintQuery.refetch()}
          isRetrying={lintQuery.isFetching}
        />
      ) : (
        <Card>
          <div className="grid gap-6 p-5 sm:p-6 xl:grid-cols-[minmax(0,30rem)_minmax(0,1fr)] xl:gap-10">
            {/* Health score */}
            <div className="flex flex-col gap-5 sm:flex-row sm:items-center">
              <HealthRing score={report.health_score} max={report.max_score} />
              <div className="min-w-0 flex-1 space-y-4">
                <div className="space-y-1.5">
                  <p className="text-[0.8125rem] font-medium text-ink-2">
                    CertyFAST health score
                  </p>
                  <Badge variant={report.passed ? "success" : "destructive"}>
                    {report.passed ? (
                      <CheckCircle2 aria-hidden="true" />
                    ) : (
                      <XCircle aria-hidden="true" />
                    )}
                    {report.passed ? "Passed" : "Failed"}
                  </Badge>
                </div>
                <dl className="grid grid-cols-3 gap-2">
                  {(
                    [
                      ["Models", report.model_count],
                      ["Measures", report.measure_count],
                      ["KPIs", report.governed_metric_count],
                    ] as const
                  ).map(([label, value]) => (
                    <Inset key={label} className="px-3 py-2.5">
                      <dt className="text-[0.6875rem] text-ink-3">{label}</dt>
                      <dd className="font-display text-lg leading-tight font-semibold text-ink tabular">
                        {value}
                      </dd>
                    </Inset>
                  ))}
                </dl>
                <div className="flex flex-wrap gap-1.5">
                  <Badge variant="destructive" dot>
                    {report.error_count} errors
                  </Badge>
                  <Badge variant="warning" dot>
                    {report.warning_count} warnings
                  </Badge>
                  <Badge variant="info" dot>
                    {report.info_count} info
                  </Badge>
                </div>
              </div>
            </div>

            {/* Category scorecard */}
            <div className="space-y-4 xl:border-l xl:border-line/80 xl:pl-10">
              <h2 className="text-[0.8125rem] font-semibold text-ink">
                Category scorecard
              </h2>
              <ul className="space-y-4">
                {report.categories.map((cat) => {
                  const pct =
                    cat.max_score > 0
                      ? Math.round((cat.score / cat.max_score) * 100)
                      : 0;
                  const tone = scoreTone(pct);
                  const label = CATEGORY_LABELS[cat.category] ?? cat.category;
                  return (
                    <li key={cat.category} className="space-y-1.5">
                      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-[0.8125rem]">
                        <span className="font-medium text-ink">{label}</span>
                        <span className="text-xs text-ink-3 tabular">
                          <span className={cn("font-semibold", tone.text)}>
                            {pct}%
                          </span>{" "}
                          · {cat.score}/{cat.max_score}
                          {cat.error_count > 0 && ` · ${cat.error_count} errors`}
                          {cat.warning_count > 0 &&
                            ` · ${cat.warning_count} warnings`}
                        </span>
                      </div>
                      <div
                        className="h-2 w-full overflow-hidden rounded-full bg-surface-sunken ring-1 ring-line/70 ring-inset"
                        role="progressbar"
                        aria-valuenow={cat.score}
                        aria-valuemin={0}
                        aria-valuemax={cat.max_score}
                        aria-label={label}
                      >
                        <div
                          className="h-full rounded-full transition-[width] duration-700 ease-out"
                          style={{ width: `${pct}%`, backgroundColor: tone.stroke }}
                        />
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
          </div>
        </Card>
      )}

      {/* Column-to-metric lineage explorer */}
      <Card>
        <CardHeader className="gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1">
            <CardTitle className="flex items-center gap-2">
              <GitBranch className="size-4 text-verdigris" aria-hidden="true" />
              Column-to-metric lineage
            </CardTitle>
            <CardDescription>
              SQLGlot traces each governed metric back through measures and
              intermediates to physical columns. Hover a node to highlight its
              path; scroll or pinch to zoom.
            </CardDescription>
          </div>
          <div className="flex items-center gap-2 sm:shrink-0">
            <label
              htmlFor="lineage-metric-filter"
              className="text-xs font-medium text-ink-3"
            >
              Metric
            </label>
            <Select value={selectedMetric} onValueChange={setSelectedMetric}>
              <SelectTrigger
                id="lineage-metric-filter"
                className="w-full min-w-[14rem] sm:w-64"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL" hint={metricNames.length}>
                  All governed metrics
                </SelectItem>
                {metricNames.map((name) => (
                  <SelectItem key={name} value={name}>
                    {name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </CardHeader>

        <CardContent className="space-y-4">
          <ul className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-ink-2">
            {NODE_TYPE_LABELS.map(([type, label]) => (
              <li key={type} className="inline-flex items-center gap-1.5">
                <span
                  className="size-2.5 rounded-full ring-2 ring-white shadow-[0_0_0_1px_rgb(15_30_46/0.1)]"
                  style={{ backgroundColor: NODE_TYPE_COLORS[type] }}
                  aria-hidden="true"
                />
                {label}
              </li>
            ))}
          </ul>

          {lineageQuery.isPending && !activeDag ? (
            <Skeleton className="h-[26rem]" />
          ) : !activeDag || !graphOption || activeDag.nodes.length === 0 ? (
            <EmptyState
              icon={GitBranch}
              size="sm"
              title="No lineage for this metric"
              description="Choose another metric, or select all governed metrics."
            />
          ) : (
            <div
              ref={graphBoxRef}
              className="relative overflow-hidden rounded-xl border border-line/80 bg-[radial-gradient(circle,rgb(15_30_46/0.07)_1px,transparent_1px)] [background-size:18px_18px]"
            >
              <EChartRenderer
                option={graphOption}
                height={graphHeight}
                ariaLabel="Column to metric semantic lineage DAG"
              />
            </div>
          )}

          {selectedMetricDetails && (
            <Inset className="grid gap-5 p-4 sm:p-5 lg:grid-cols-2">
              <div className="space-y-4">
                <div>
                  <h3 className="text-[0.9375rem] font-semibold text-ink">
                    {selectedMetricDetails.metric_label}
                  </h3>
                  <p className="mt-0.5 text-xs text-ink-3">
                    {toSentenceCase(selectedMetricDetails.metric_type)} metric
                    {selectedMetricDetails.time_dimension_column && (
                      <>
                        {" "}
                        · time dimension{" "}
                        <code className="text-[0.6875rem] text-ink-2">
                          {selectedMetricDetails.time_dimension_column}
                        </code>
                      </>
                    )}
                  </p>
                </div>

                <div>
                  <p className="mb-1.5 text-xs font-medium text-ink-3">
                    Upstream tables
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {selectedMetricDetails.upstream_tables.map((t) => (
                      <Badge key={t} variant="outline" className="font-mono text-[0.6875rem]">
                        {t}
                      </Badge>
                    ))}
                  </div>
                </div>

                <div>
                  <p className="mb-1.5 text-xs font-medium text-ink-3">
                    Upstream columns
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {selectedMetricDetails.upstream_columns.map((c) => (
                      <Badge key={c} variant="secondary" className="font-mono text-[0.6875rem]">
                        {c}
                      </Badge>
                    ))}
                  </div>
                </div>
              </div>

              <div className="min-w-0 space-y-1.5">
                <p className="text-xs font-medium text-ink-3">Compiled metric SQL</p>
                <pre
                  className="scroll-thin max-h-56 overflow-auto rounded-xl bg-code p-3.5 font-mono text-[0.75rem] leading-relaxed break-words whitespace-pre-wrap text-[#c9d4df]"
                  tabIndex={0}
                >
                  {selectedMetricDetails.compiled_sql}
                </pre>
              </div>
            </Inset>
          )}
        </CardContent>
      </Card>

      {/* Lint findings */}
      {report && (
        <Card>
          <CardHeader className="gap-4 md:flex-row md:items-start md:justify-between">
            <div className="space-y-1">
              <CardTitle className="flex items-center gap-2">
                <Layers className="size-4 text-verdigris" aria-hidden="true" />
                Lint findings
                <span className="font-normal text-ink-3 tabular">
                  ({filteredFindings.length})
                </span>
              </CardTitle>
              <CardDescription>
                Rule-level diagnostics across the semantic layer, each with a
                suggested fix.
              </CardDescription>
            </div>
            <SegmentedControl
              ariaLabel="Filter governance findings by severity"
              size="sm"
              value={findingSeverity}
              onChange={setFindingSeverity}
              options={[
                { value: "ALL", label: "All", count: report.findings.length },
                {
                  value: "ERROR",
                  label: "Errors",
                  count: report.error_count,
                  dotColor: severityAccent("ERROR"),
                },
                {
                  value: "WARNING",
                  label: "Warnings",
                  count: report.warning_count,
                  dotColor: severityAccent("WARNING"),
                },
                {
                  value: "INFO",
                  label: "Info",
                  count: report.info_count,
                  dotColor: severityAccent("INFO"),
                },
              ]}
            />
          </CardHeader>
          <CardContent>
            {filteredFindings.length === 0 ? (
              <EmptyState
                icon={CheckCircle2}
                tone="verdigris"
                size="sm"
                title="Nothing to fix here"
                description="No findings match this severity."
              />
            ) : (
              <>
                {/* ≥ md: table */}
                <div className="scroll-thin hidden overflow-x-auto rounded-xl border border-line md:block">
                  <table className="w-full border-collapse text-left text-[0.8125rem]">
                    <thead className="bg-surface-sunken text-xs text-ink-3">
                      <tr>
                        <th scope="col" className="border-b border-line px-4 py-2.5 font-medium">
                          Severity
                        </th>
                        <th scope="col" className="border-b border-line px-4 py-2.5 font-medium">
                          Rule
                        </th>
                        <th scope="col" className="border-b border-line px-4 py-2.5 font-medium">
                          Location
                        </th>
                        <th scope="col" className="border-b border-line px-4 py-2.5 font-medium">
                          Finding and fix
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line/70">
                      {filteredFindings.map((finding, idx) => (
                        <tr
                          key={`${finding.rule_id}-${idx}`}
                          className="align-top transition-colors hover:bg-surface-sunken/50"
                        >
                          <td className="px-4 py-3">
                            <FindingSeverityBadge severity={finding.severity} />
                          </td>
                          <td className="px-4 py-3 font-mono text-[0.75rem] whitespace-nowrap text-ink">
                            {finding.rule_id}
                          </td>
                          <td className="max-w-[16rem] px-4 py-3 font-mono text-[0.75rem] break-words text-ink-3">
                            {finding.location}
                          </td>
                          <td className="space-y-1 px-4 py-3">
                            <p className="font-medium text-ink">{finding.message}</p>
                            <p className="text-ink-3">
                              <span className="font-medium text-ink-2">Fix:</span>{" "}
                              {finding.remediation}
                            </p>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* < md: stacked cards */}
                <ul className="space-y-3 md:hidden">
                  {filteredFindings.map((finding, idx) => (
                    <li
                      key={`${finding.rule_id}-${idx}-m`}
                      className="space-y-2 rounded-xl border border-line bg-surface p-4"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <FindingSeverityBadge severity={finding.severity} />
                        <code className="text-[0.75rem] text-ink">{finding.rule_id}</code>
                      </div>
                      <p className="text-[0.8125rem] font-medium text-ink">
                        {finding.message}
                      </p>
                      <p className="text-[0.8125rem] text-ink-3">
                        <span className="font-medium text-ink-2">Fix:</span>{" "}
                        {finding.remediation}
                      </p>
                      <p className="font-mono text-[0.6875rem] break-words text-ink-4">
                        {finding.location}
                      </p>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
