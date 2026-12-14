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
} from "@/components/ui/card";
import {
  downloadSemanticExport,
  fetchSemanticLineage,
  fetchSemanticLint,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";
import type { LineageDAG, LineageNode } from "@/types/api";

const CATEGORY_LABELS: Record<string, string> = {
  schema_drift: "Schema Drift",
  join_fanout_safety: "Join Fanout Safety",
  unused_undocumented: "Unused & Undocumented",
  formula_naming: "Formula & Naming",
  lineage_completeness: "Lineage Completeness",
};

const NODE_TIER_X: Record<LineageNode["node_type"], number> = {
  physical_column: 80,
  intermediate: 320,
  measure: 560,
  metric: 820,
};

const NODE_TYPE_COLORS: Record<LineageNode["node_type"], string> = {
  physical_column: "#0369a1",
  intermediate: "#6d28d9",
  measure: "#b45309",
  metric: "#0f766e",
};

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function buildLineageGraphOption(dag: LineageDAG): EChartsOption {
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

  const positionedNodes = (
    Object.keys(buckets) as Array<LineageNode["node_type"]>
  ).flatMap((tier) => {
    const nodes = buckets[tier];
    const stepY = canvasHeight / (nodes.length + 1);
    return nodes.map((node, idx) => ({
      id: node.node_id,
      name: node.label,
      x: NODE_TIER_X[tier],
      y: Math.round((idx + 1) * stepY),
      symbolSize: tier === "metric" ? 20 : 14,
      value: node.expression_sql || node.node_id,
      itemStyle: {
        color: NODE_TYPE_COLORS[tier],
        borderColor: "#ffffff",
        borderWidth: 1.5,
      },
      label: {
        show: true,
        position: tier === "metric" ? ("left" as const) : ("right" as const),
        fontSize: 11,
        color: "#0f172a",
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
            ? `<br/><span style="color:#64748b">Source:</span> ${safeTable}${safeCol ? `.${safeCol}` : ""}`
            : "";
          const sqlInfo = safeSql
            ? `<br/><code style="font-size:11px">${safeSql}</code>`
            : "";
          return `<strong>${safeLabel}</strong> <span style="opacity:.75">[${safeType}]</span>${tableInfo}${sqlInfo}`;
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
      color: "#94a3b8",
      curveness: 0.12,
      width: 1.5,
    },
  }));

  return {
    tooltip: { trigger: "item" },
    series: [
      {
        type: "graph",
        layout: "none",
        roam: true,
        draggable: false,
        edgeSymbol: ["none", "arrow"],
        edgeSymbolSize: [4, 8],
        data: positionedNodes,
        links,
        emphasis: {
          focus: "adjacency",
          lineStyle: { width: 2.5, color: "#1e40af" },
        },
      },
    ],
  };
}

export function GovernanceLineageTab(): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const [selectedMetric, setSelectedMetric] = useState<string>("ALL");
  const [findingSeverity, setFindingSeverity] = useState<string>("ALL");
  const [exportError, setExportError] = useState<string | null>(null);
  const [isExporting, setIsExporting] = useState<"markdown" | "json" | null>(
    null,
  );

  const lintQuery = useQuery({
    queryKey: ["semantic", "lint", activePersona],
    queryFn: () => fetchSemanticLint(activePersona, false),
    retry: 1,
  });

  const lineageQuery = useQuery({
    queryKey: ["semantic", "lineage", activePersona, selectedMetric],
    queryFn: () => fetchSemanticLineage(activePersona, selectedMetric),
    retry: 1,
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

  const graphOption = useMemo(() => {
    if (!activeDag) return null;
    return buildLineageGraphOption(activeDag);
  }, [activeDag]);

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
    <div className="space-y-6">
      {/* Top Scorecard & Export Card */}
      <Card>
        <CardHeader>
          <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
            <div className="space-y-1">
              <CardTitle className="flex items-center gap-2 text-lg">
                <ShieldCheck
                  className="h-5 w-5 text-primary"
                  aria-hidden="true"
                />
                CertyFAST Semantic Governance &amp; Lineage
              </CardTitle>
              <CardDescription>
                Automated semantic-layer linting across schema drift, join
                fanout safety, naming hygiene, and SQLGlot column-to-metric
                provenance.
              </CardDescription>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={isExporting !== null}
                onClick={() => void handleExport("markdown")}
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                {isExporting === "markdown"
                  ? "Exporting..."
                  : "Export Markdown"}
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={isExporting !== null}
                onClick={() => void handleExport("json")}
              >
                <FileJson className="h-3.5 w-3.5" aria-hidden="true" />
                {isExporting === "json" ? "Exporting..." : "Export JSON"}
              </Button>
            </div>
          </div>
          {exportError && (
            <p className="mt-2 text-xs text-rose-700" role="alert">
              {exportError}
            </p>
          )}
        </CardHeader>

        <CardContent>
          {lintQuery.isPending ? (
            <div className="h-40 animate-pulse rounded-md bg-muted" />
          ) : lintQuery.isError || !report ? (
            <div className="rounded-md border border-rose-200 bg-rose-50 p-4 text-sm text-rose-900">
              Unable to load CertyFAST governance report:{" "}
              {lintQuery.error instanceof Error
                ? lintQuery.error.message
                : "API unavailable."}
            </div>
          ) : (
            <div className="grid gap-6 lg:grid-cols-12">
              {/* Overall Health Score + Counts */}
              <div className="space-y-4 rounded-lg border border-border bg-muted/20 p-4 lg:col-span-4">
                <div className="flex items-start justify-between">
                  <div>
                    <p className="text-xs font-medium text-muted-foreground">
                      CertyFAST Health Score
                    </p>
                    <p className="mt-1 font-mono text-3xl font-bold text-foreground">
                      {report.health_score}
                      <span className="text-base font-normal text-muted-foreground">
                        /{report.max_score}
                      </span>
                    </p>
                  </div>
                  <Badge variant={report.passed ? "success" : "destructive"}>
                    {report.passed ? (
                      <span className="inline-flex items-center gap-1">
                        <CheckCircle2 className="h-3 w-3" />
                        Passed
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1">
                        <XCircle className="h-3 w-3" />
                        Failed
                      </span>
                    )}
                  </Badge>
                </div>

                <div className="grid grid-cols-3 gap-2 text-center text-xs">
                  <div className="rounded-md border border-border bg-card p-2">
                    <p className="font-mono text-base font-bold text-foreground">
                      {report.model_count}
                    </p>
                    <p className="text-muted-foreground">Models</p>
                  </div>
                  <div className="rounded-md border border-border bg-card p-2">
                    <p className="font-mono text-base font-bold text-foreground">
                      {report.measure_count}
                    </p>
                    <p className="text-muted-foreground">Measures</p>
                  </div>
                  <div className="rounded-md border border-border bg-card p-2">
                    <p className="font-mono text-base font-bold text-foreground">
                      {report.governed_metric_count}
                    </p>
                    <p className="text-muted-foreground">KPIs</p>
                  </div>
                </div>

                <div className="flex flex-wrap gap-2 text-xs">
                  <Badge variant="destructive">
                    Errors: {report.error_count}
                  </Badge>
                  <Badge variant="warning">
                    Warnings: {report.warning_count}
                  </Badge>
                  <Badge variant="info">Info: {report.info_count}</Badge>
                </div>
              </div>

              {/* 5 Category Progress Bars */}
              <div className="space-y-3 lg:col-span-8">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Category Scorecard (5 Dimensions)
                </h3>
                <div className="space-y-3">
                  {report.categories.map((cat) => {
                    const pct =
                      cat.max_score > 0
                        ? Math.round((cat.score / cat.max_score) * 100)
                        : 0;
                    return (
                      <div key={cat.category} className="space-y-1">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-medium text-foreground">
                            {CATEGORY_LABELS[cat.category] ?? cat.category}
                          </span>
                          <span className="font-mono text-muted-foreground">
                            {cat.score}/{cat.max_score} ({pct}%)
                            {cat.error_count > 0 &&
                              ` · ${cat.error_count} errors`}
                            {cat.warning_count > 0 &&
                              ` · ${cat.warning_count} warnings`}
                          </span>
                        </div>
                        <div
                          className="h-2.5 w-full overflow-hidden rounded-full bg-muted"
                          role="progressbar"
                          aria-valuenow={cat.score}
                          aria-valuemin={0}
                          aria-valuemax={cat.max_score}
                          aria-label={
                            CATEGORY_LABELS[cat.category] ?? cat.category
                          }
                        >
                          <div
                            className={cn(
                              "h-full rounded-full transition-all",
                              pct >= 90
                                ? "bg-emerald-600"
                                : pct >= 70
                                  ? "bg-amber-500"
                                  : "bg-rose-600",
                            )}
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Column-to-Metric Lineage Explorer */}
      <Card>
        <CardHeader>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1">
              <CardTitle className="flex items-center gap-2 text-base">
                <GitBranch
                  className="h-4 w-4 text-primary"
                  aria-hidden="true"
                />
                Column-to-Metric Lineage Explorer
              </CardTitle>
              <CardDescription className="text-xs">
                Interactive SQLGlot DAG tracing{" "}
                <span className="font-mono">
                  physical_column &rarr; intermediate &rarr; measure &rarr;
                  metric
                </span>
              </CardDescription>
            </div>

            <div className="flex items-center gap-2">
              <label
                htmlFor="lineage-metric-filter"
                className="text-xs font-medium text-muted-foreground"
              >
                Metric
              </label>
              <select
                id="lineage-metric-filter"
                value={selectedMetric}
                onChange={(e) => setSelectedMetric(e.target.value)}
                className="h-8 rounded-md border border-border bg-background px-2.5 text-xs font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <option value="ALL">
                  All Governed Metrics ({metricNames.length})
                </option>
                {metricNames.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </CardHeader>

        <CardContent className="space-y-4">
          {/* Legend */}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            {(
              [
                ["physical_column", "Physical Column"],
                ["intermediate", "Intermediate"],
                ["measure", "Measure"],
                ["metric", "Governed Metric"],
              ] as const
            ).map(([type, label]) => (
              <span
                key={type}
                className="inline-flex items-center gap-1.5 rounded-md border border-border bg-muted/30 px-2 py-0.5"
              >
                <span
                  className="h-2.5 w-2.5 rounded-full"
                  style={{ backgroundColor: NODE_TYPE_COLORS[type] }}
                  aria-hidden="true"
                />
                {label}
              </span>
            ))}
          </div>

          {lineageQuery.isPending && !activeDag ? (
            <div className="h-80 animate-pulse rounded-md bg-muted" />
          ) : !activeDag || !graphOption || activeDag.nodes.length === 0 ? (
            <div className="rounded-md border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
              No lineage nodes available for the selected metric.
            </div>
          ) : (
            <div className="rounded-lg border border-border bg-card p-2">
              <EChartRenderer
                option={graphOption}
                height={380}
                ariaLabel="Column to metric semantic lineage DAG"
              />
            </div>
          )}

          {/* Selected Metric Upstream Provenance & Compiled SQL */}
          {selectedMetricDetails && (
            <div className="grid gap-4 rounded-lg border border-border bg-muted/20 p-4 lg:grid-cols-2">
              <div className="space-y-3">
                <div>
                  <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    {selectedMetricDetails.metric_label} (
                    {selectedMetricDetails.metric_type})
                  </h4>
                  {selectedMetricDetails.time_dimension_column && (
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      Time dimension:{" "}
                      <span className="font-mono text-foreground">
                        {selectedMetricDetails.time_dimension_column}
                      </span>
                    </p>
                  )}
                </div>

                <div>
                  <p className="mb-1 text-xs font-medium text-muted-foreground">
                    Upstream Tables
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {selectedMetricDetails.upstream_tables.map((t) => (
                      <Badge key={t} variant="outline" className="font-mono">
                        {t}
                      </Badge>
                    ))}
                  </div>
                </div>

                <div>
                  <p className="mb-1 text-xs font-medium text-muted-foreground">
                    Upstream Columns
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {selectedMetricDetails.upstream_columns.map((c) => (
                      <Badge key={c} variant="secondary" className="font-mono">
                        {c}
                      </Badge>
                    ))}
                  </div>
                </div>
              </div>

              <div className="space-y-1.5">
                <p className="text-xs font-medium text-muted-foreground">
                  Compiled Metric SQL
                </p>
                <pre className="max-h-48 overflow-auto rounded-md border border-border bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-slate-100">
                  {selectedMetricDetails.compiled_sql}
                </pre>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Findings Table */}
      {report && (
        <Card>
          <CardHeader>
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Layers className="h-4 w-4 text-primary" aria-hidden="true" />
                  Governance Lint Findings ({filteredFindings.length})
                </CardTitle>
                <CardDescription className="text-xs">
                  Rule-level diagnostics and remediation guidance across the
                  semantic layer.
                </CardDescription>
              </div>
              <select
                aria-label="Filter governance findings by severity"
                value={findingSeverity}
                onChange={(e) => setFindingSeverity(e.target.value)}
                className="h-8 rounded-md border border-border bg-background px-2.5 text-xs font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <option value="ALL">All Findings ({report.findings.length})</option>
                <option value="ERROR">ERROR ({report.error_count})</option>
                <option value="WARNING">WARNING ({report.warning_count})</option>
                <option value="INFO">INFO ({report.info_count})</option>
              </select>
            </div>
          </CardHeader>
          <CardContent>
            {filteredFindings.length === 0 ? (
              <div className="rounded-md border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
                No lint findings match the selected severity filter.
              </div>
            ) : (
              <div className="overflow-x-auto rounded-md border border-border">
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="bg-muted/70 text-muted-foreground">
                    <tr>
                      <th className="border-b border-border px-3 py-2 font-semibold">
                        Severity
                      </th>
                      <th className="border-b border-border px-3 py-2 font-semibold">
                        Rule
                      </th>
                      <th className="border-b border-border px-3 py-2 font-semibold">
                        Location
                      </th>
                      <th className="border-b border-border px-3 py-2 font-semibold">
                        Message &amp; Remediation
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border bg-card">
                    {filteredFindings.map((finding, idx) => (
                      <tr key={`${finding.rule_id}-${idx}`}>
                        <td className="px-3 py-2.5 align-top">
                          <Badge
                            variant={
                              finding.severity === "ERROR"
                                ? "destructive"
                                : finding.severity === "WARNING"
                                  ? "warning"
                                  : "info"
                            }
                          >
                            {finding.severity}
                          </Badge>
                        </td>
                        <td className="px-3 py-2.5 align-top font-mono whitespace-nowrap text-foreground">
                          {finding.rule_id}
                        </td>
                        <td className="px-3 py-2.5 align-top font-mono text-muted-foreground">
                          {finding.location}
                        </td>
                        <td className="px-3 py-2.5 align-top space-y-1">
                          <p className="font-medium text-foreground">
                            {finding.message}
                          </p>
                          <p className="text-muted-foreground">
                            <span className="font-medium">Remediation:</span>{" "}
                            {finding.remediation}
                          </p>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
