/**
 * Purpose:
 *   Deterministic chart view-mode inference, ECharts 6 option compilation,
 *   RFC-4180 CSV export, and SQL line-diff utilities.
 */
import type { EChartsOption } from "echarts";

import type { ChartSpecData, DataRowsData } from "@/types/sse";

export type ChartViewMode =
  | "line"
  | "bar"
  | "stacked_bar"
  | "scatter"
  | "kpi_card"
  | "table";

export const CHART_VIEW_OPTIONS: ReadonlyArray<{
  mode: ChartViewMode;
  label: string;
}> = [
  { mode: "bar", label: "Bar" },
  { mode: "line", label: "Line" },
  { mode: "stacked_bar", label: "Stacked" },
  { mode: "scatter", label: "Scatter" },
  { mode: "kpi_card", label: "KPI" },
  { mode: "table", label: "Table" },
] as const;

/**
 * Categorical series palette, assigned in this fixed order (never cycled by rank).
 * Validated with the dataviz six-check script on a white surface: adjacent CVD
 * ΔE ≥ 9.8, normal-vision ΔE ≥ 23.5. Gold (slot 4) sits below 3:1 contrast, so
 * the Table view is always available as relief.
 */
export const ENTERPRISE_PALETTE = [
  "#0d8f84",
  "#e8703a",
  "#3a64e0",
  "#e0a516",
  "#d65f9e",
  "#6a4ce2",
];

export const CHART_FONT_FAMILY =
  '"Instrument Sans Variable", "Instrument Sans", ui-sans-serif, system-ui, sans-serif';

const INK = "#0f1e2e";
const INK_SECONDARY = "#5f6f82";
const GRID_LINE = "#e7ecf0";
const AXIS_LINE = "#cdd6de";

const TITLE_STYLE = {
  fontSize: 13,
  fontWeight: 600,
  color: INK,
  fontFamily: CHART_FONT_FAMILY,
} as const;

export const CHART_TOOLTIP_BASE = {
  backgroundColor: "rgba(255,255,255,0.97)",
  borderColor: "#e1e7ec",
  borderWidth: 1,
  padding: [8, 12],
  textStyle: { color: INK, fontSize: 12, fontFamily: CHART_FONT_FAMILY },
  extraCssText:
    "border-radius:10px;box-shadow:0 14px 34px -14px rgba(15,30,46,.3);",
};

const compactNumber = new Intl.NumberFormat(undefined, {
  notation: "compact",
  maximumFractionDigits: 1,
});

function formatAxisValue(value: number): string {
  return Math.abs(value) >= 10_000
    ? compactNumber.format(value)
    : value.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

const VALUE_AXIS_STYLE = {
  axisLabel: {
    color: INK_SECONDARY,
    fontSize: 11,
    fontFamily: CHART_FONT_FAMILY,
    formatter: formatAxisValue,
  },
  axisLine: { show: false },
  axisTick: { show: false },
  splitLine: { lineStyle: { color: GRID_LINE, width: 1 } },
  nameTextStyle: { color: INK_SECONDARY, fontSize: 11 },
};

function isNumericValue(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function toNumeric(value: unknown): number | null {
  if (isNumericValue(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

export function inferChartMode(
  chartSpec?: ChartSpecData | null,
  dataRows?: DataRowsData | null,
): ChartViewMode {
  const option = chartSpec?.option as Record<string, unknown> | undefined;
  const series = Array.isArray(option?.series)
    ? (option.series as Array<Record<string, unknown>>)
    : [];

  if (series.length === 0) {
    if (dataRows && dataRows.rows.length > 0) {
      if (dataRows.rows.length === 1) {
        return "kpi_card";
      }
      return "table";
    }
    return "table";
  }

  const firstType = String(series[0]?.type ?? "");
  if (firstType === "gauge") return "kpi_card";
  if (firstType === "scatter") return "scatter";
  if (firstType === "line") return "line";
  if (firstType === "bar") {
    const hasStack = series.some((s) => Boolean(s.stack));
    return hasStack ? "stacked_bar" : "bar";
  }
  return "bar";
}

function inferAxesFields(dataRows: DataRowsData): {
  xField: string | null;
  yFields: string[];
} {
  const { columns, rows } = dataRows;
  if (columns.length === 0 || rows.length === 0) {
    return { xField: null, yFields: [] };
  }

  const yFields = columns.filter((col) =>
    rows.some((row) => toNumeric(row[col]) !== null),
  );
  const nonNumeric = columns.filter((col) => !yFields.includes(col));
  const xField = nonNumeric[0] ?? columns[0] ?? null;

  return {
    xField,
    yFields: yFields.filter((y) => y !== xField || yFields.length === 1),
  };
}

export interface KpiMetricSummary {
  key: string;
  label: string;
  value: string;
  rawValue: number | string | boolean | null;
  contextLabel?: string;
}

export function extractKpiSummaries(
  dataRows?: DataRowsData | null,
  chartSpec?: ChartSpecData | null,
): KpiMetricSummary[] {
  if (!dataRows || dataRows.rows.length === 0) {
    const option = chartSpec?.option as Record<string, unknown> | undefined;
    const series = Array.isArray(option?.series)
      ? (option.series as Array<Record<string, unknown>>)
      : [];
    const first = series[0];
    if (first && first.type === "gauge" && Array.isArray(first.data)) {
      const datum = first.data[0] as Record<string, unknown> | undefined;
      if (datum) {
        return [
          {
            key: String(datum.name ?? "metric"),
            label: formatColumnHeader(String(datum.name ?? "KPI")),
            value: formatCellValue(
              typeof datum.value === "number" ? datum.value : String(datum.value ?? "—"),
            ),
            rawValue:
              typeof datum.value === "number" ? datum.value : null,
          },
        ];
      }
    }
    return [];
  }

  const firstRow = dataRows.rows[0] ?? {};
  const { xField, yFields } = inferAxesFields(dataRows);
  const contextVal =
    xField && firstRow[xField] != null ? String(firstRow[xField]) : undefined;

  const targetCols =
    yFields.length > 0 ? yFields : dataRows.columns.slice(0, 4);

  return targetCols.slice(0, 6).map((col) => {
    const raw = firstRow[col] ?? null;
    return {
      key: col,
      label: formatColumnHeader(col),
      value: formatCellValue(raw),
      rawValue: raw,
      contextLabel:
        dataRows.rows.length === 1
          ? contextVal
          : `${dataRows.rows.length.toLocaleString()} rows (showing row 1)`,
    };
  });
}

function sanitizeUntrustedOption(
  raw: Record<string, unknown>,
): Record<string, unknown> {
  const safe: Record<string, unknown> = { ...raw };
  if (typeof safe.tooltip === "object" && safe.tooltip !== null && !Array.isArray(safe.tooltip)) {
    const tooltipCopy = { ...(safe.tooltip as Record<string, unknown>) };
    delete tooltipCopy.formatter;
    delete tooltipCopy.renderMode;
    safe.tooltip = tooltipCopy;
  }
  if (typeof safe.title === "object" && safe.title !== null && !Array.isArray(safe.title)) {
    const titleCopy = { ...(safe.title as Record<string, unknown>) };
    delete titleCopy.link;
    delete titleCopy.sublink;
    safe.title = titleCopy;
  }
  return safe;
}

export function buildChartOptionForMode(
  mode: ChartViewMode,
  chartSpec?: ChartSpecData | null,
  dataRows?: DataRowsData | null,
): EChartsOption {
  const titleText = chartSpec?.title ?? "SentinelBI Visualization";

  // If mode matches the backend-compiled chart_spec mode, preserve sanitized backend option
  // enhanced with enterprise palette, crisp grid padding, and readable axis labels.
  if (chartSpec?.option && mode === inferChartMode(chartSpec, dataRows)) {
    const base = sanitizeUntrustedOption(
      chartSpec.option as Record<string, unknown>,
    );
    const baseTooltip =
      typeof base.tooltip === "object" && base.tooltip && !Array.isArray(base.tooltip)
        ? (base.tooltip as Record<string, unknown>)
        : {};
    const hasLegend =
      typeof base.legend === "object" &&
      base.legend !== null &&
      !Array.isArray(base.legend) &&
      (base.legend as Record<string, unknown>).show !== false;
    return {
      color: ENTERPRISE_PALETTE,
      textStyle: { fontFamily: CHART_FONT_FAMILY },
      ...base,
      tooltip: { ...CHART_TOOLTIP_BASE, ...baseTooltip },
      title: {
        ...(typeof base.title === "object" && base.title ? base.title : {}),
        text: titleText,
        top: 4,
        left: 4,
        textStyle: TITLE_STYLE,
      },
      ...(hasLegend
        ? {
            legend: {
              ...(base.legend as Record<string, unknown>),
              top: 32,
              left: 4,
            },
          }
        : {}),
      grid:
        typeof base.grid === "object" && base.grid
          ? { containLabel: true, ...base.grid, top: hasLegend ? 68 : 48 }
          : { left: 52, right: 24, top: hasLegend ? 68 : 48, bottom: 36, containLabel: true },
    } as EChartsOption;
  }

  if (!dataRows || dataRows.rows.length === 0 || mode === "table") {
    return chartSpec?.option
      ? (sanitizeUntrustedOption(
          chartSpec.option as Record<string, unknown>,
        ) as EChartsOption)
      : {
          title: { text: titleText, textStyle: TITLE_STYLE },
          series: [],
        };
  }

  const { xField, yFields } = inferAxesFields(dataRows);
  if (yFields.length === 0) {
    return {
      title: { text: titleText, textStyle: TITLE_STYLE },
      series: [],
    };
  }

  if (mode === "kpi_card") {
    const primary = yFields[0];
    const numVal = toNumeric(dataRows.rows[0]?.[primary]) ?? 0;
    return {
      color: ENTERPRISE_PALETTE,
      textStyle: { fontFamily: CHART_FONT_FAMILY },
      title: { text: titleText, textStyle: TITLE_STYLE },
      series: [
        {
          type: "gauge",
          name: primary,
          detail: { formatter: "{value}", fontSize: 20, color: INK },
          data: [{ value: Number(numVal.toFixed(2)), name: formatColumnHeader(primary) }],
        },
      ],
    };
  }

  if (mode === "scatter") {
    const xCol = yFields[0];
    const yCol = yFields[1] ?? yFields[0];
    const pts = dataRows.rows.map((row, idx) => [
      toNumeric(row[xCol]) ?? idx,
      toNumeric(row[yCol]) ?? 0,
      xField ? String(row[xField] ?? idx) : String(idx),
    ]);
    return {
      color: ENTERPRISE_PALETTE,
      textStyle: { fontFamily: CHART_FONT_FAMILY },
      title: { text: titleText, textStyle: TITLE_STYLE },
      tooltip: { ...CHART_TOOLTIP_BASE, trigger: "item" },
      grid: { left: 56, right: 24, top: 52, bottom: 40, containLabel: true },
      xAxis: {
        type: "value",
        name: formatColumnHeader(xCol),
        nameLocation: "middle",
        nameGap: 28,
        ...VALUE_AXIS_STYLE,
      },
      yAxis: {
        type: "value",
        name: formatColumnHeader(yCol),
        ...VALUE_AXIS_STYLE,
      },
      series: [
        {
          name: `${formatColumnHeader(xCol)} vs ${formatColumnHeader(yCol)}`,
          type: "scatter",
          symbolSize: 10,
          itemStyle: { borderColor: "#ffffff", borderWidth: 2, opacity: 0.92 },
          emphasis: { scale: 1.3 },
          data: pts,
        },
      ],
    };
  }

  const categories = dataRows.rows.map((row, idx) =>
    xField ? String(row[xField] ?? idx) : String(idx),
  );
  const echartType = mode === "line" ? "line" : "bar";
  const isStacked = mode === "stacked_bar";

  const isSingleSeries = yFields.length === 1;

  return {
    color: ENTERPRISE_PALETTE,
    textStyle: { fontFamily: CHART_FONT_FAMILY },
    title: { text: titleText, top: 4, left: 4, textStyle: TITLE_STYLE },
    tooltip: {
      ...CHART_TOOLTIP_BASE,
      trigger: "axis",
      axisPointer:
        echartType === "line"
          ? { type: "line", lineStyle: { color: AXIS_LINE, width: 1 } }
          : { type: "shadow", shadowStyle: { color: "rgba(15,30,46,0.04)" } },
    },
    legend: {
      show: yFields.length > 1,
      top: 32,
      left: 4,
      icon: "roundRect",
      itemWidth: 10,
      itemHeight: 10,
      itemGap: 14,
      textStyle: { fontSize: 11, color: "#3d4d5e", fontFamily: CHART_FONT_FAMILY },
    },
    grid: {
      left: 56,
      right: 24,
      top: yFields.length > 1 ? 68 : 48,
      bottom: 36,
      containLabel: true,
    },
    xAxis: {
      type: "category",
      data: categories,
      axisLine: { lineStyle: { color: AXIS_LINE } },
      axisTick: { show: false },
      axisLabel: {
        color: INK_SECONDARY,
        fontSize: 11,
        fontFamily: CHART_FONT_FAMILY,
        rotate: categories.length > 8 ? 25 : 0,
        hideOverlap: true,
      },
    },
    yAxis: {
      type: "value",
      ...VALUE_AXIS_STYLE,
    },
    series: yFields.map((yCol) => ({
      name: formatColumnHeader(yCol),
      type: echartType,
      smooth: echartType === "line",
      stack: isStacked ? "total" : undefined,
      barMaxWidth: echartType === "bar" ? 24 : undefined,
      barGap: echartType === "bar" && !isStacked ? "12%" : undefined,
      lineStyle: echartType === "line" ? { width: 2, cap: "round", join: "round" } : undefined,
      symbol: echartType === "line" ? "circle" : undefined,
      symbolSize: echartType === "line" ? 8 : undefined,
      showSymbol: echartType === "line" ? dataRows.rows.length <= 24 : undefined,
      areaStyle:
        echartType === "line" && isSingleSeries ? { opacity: 0.08 } : undefined,
      itemStyle:
        echartType === "bar"
          ? isStacked
            ? { borderColor: "#ffffff", borderWidth: 1 }
            : { borderRadius: [4, 4, 0, 0] }
          : { borderColor: "#ffffff", borderWidth: 2 },
      emphasis: { focus: "series" as const },
      data: dataRows.rows.map((row) => {
        const val = toNumeric(row[yCol]);
        return val !== null ? Number(val.toFixed(4)) : 0;
      }),
    })),
  } as EChartsOption;
}

export function formatColumnHeader(name: string): string {
  return name
    .replace(/_/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function formatCellValue(
  value: string | number | boolean | null | undefined,
): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return "—";
    if (Number.isInteger(value)) return value.toLocaleString();
    return value.toLocaleString(undefined, {
      minimumFractionDigits: 0,
      maximumFractionDigits: 2,
    });
  }
  return value;
}

function escapeCsvCell(raw: unknown): string {
  if (raw === null || raw === undefined) return "";
  let str = String(raw);
  // Neutralize spreadsheet formula injection for string values while leaving negative numbers intact.
  const isNumericString =
    typeof raw === "number" || /^-?\d+(?:\.\d+)?$/.test(str.trim());
  if (!isNumericString && /^[=+@\t\r-]/.test(str)) {
    str = `'${str}`;
  }
  if (/[",\r\n]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

export function exportRowsToCsv(
  dataRows: DataRowsData,
  filenamePrefix = "sentinelbi-export",
): void {
  const headerLine = dataRows.columns.map(escapeCsvCell).join(",");
  const bodyLines = dataRows.rows.map((row) =>
    dataRows.columns.map((col) => escapeCsvCell(row[col])).join(","),
  );
  const csvContent = [headerLine, ...bodyLines].join("\r\n");
  const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${filenamePrefix}-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export interface DiffLine {
  kind: "context" | "removed" | "added";
  text: string;
}

/**
 * Simple LCS-based line diff between Original SQL and FinOps Optimized SQL.
 */
export function computeSqlLineDiff(
  originalSql: string,
  optimizedSql: string,
): DiffLine[] {
  const a = originalSql.split(/\r?\n/);
  const b = optimizedSql.split(/\r?\n/);
  const m = a.length;
  const n = b.length;

  const dp: number[][] = Array.from({ length: m + 1 }, () =>
    Array<number>(n + 1).fill(0),
  );
  for (let i = m - 1; i >= 0; i -= 1) {
    for (let j = n - 1; j >= 0; j -= 1) {
      dp[i][j] =
        a[i] === b[j]
          ? dp[i + 1][j + 1] + 1
          : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }

  const lines: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      lines.push({ kind: "context", text: a[i] });
      i += 1;
      j += 1;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      lines.push({ kind: "removed", text: a[i] });
      i += 1;
    } else {
      lines.push({ kind: "added", text: b[j] });
      j += 1;
    }
  }
  while (i < m) {
    lines.push({ kind: "removed", text: a[i] });
    i += 1;
  }
  while (j < n) {
    lines.push({ kind: "added", text: b[j] });
    j += 1;
  }
  return lines;
}
