/**
 * Purpose:
 *   Proactive Anomalies Panel displaying RLS-scoped statistical Z-Score alerts,
 *   live 30-day Z-Score scan trigger, and one-click Copilot root-cause drilldown.
 */
import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  CalendarDays,
  CheckCircle2,
  Loader2,
  Radar,
  RefreshCw,
  SearchCheck,
  SearchX,
} from "lucide-react";

import { DeviationGauge } from "@/components/anomalies/DeviationGauge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/state";
import { useAnomalies } from "@/hooks/useCockpitQueries";
import { scanAnomalies } from "@/lib/api";
import { formatColumnHeader } from "@/lib/chartBuilder";
import { severityAccent, severityBadgeVariant, toSentenceCase } from "@/lib/severity";
import { cn, formatRegionList } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";
import type { AnomalyAlertItem, AnomalyScanResponse } from "@/types/api";

const SEVERITY_FILTERS = [
  { value: "ALL", label: "All alerts" },
  { value: "CRITICAL", label: "Critical" },
  { value: "HIGH", label: "High" },
  { value: "MEDIUM", label: "Medium" },
] as const;

function SeverityFilterTiles({
  value,
  onChange,
  counts,
  isLoading,
}: {
  value: string;
  onChange: (value: string) => void;
  counts: Record<string, number>;
  isLoading: boolean;
}): React.ReactElement {
  return (
    <div
      role="group"
      aria-label="Filter anomalies by severity"
      className="grid grid-cols-2 gap-3 md:grid-cols-4"
    >
      {SEVERITY_FILTERS.map((opt) => {
        const active = value === opt.value;
        const accent =
          opt.value === "ALL" ? "var(--verdigris)" : severityAccent(opt.value);
        return (
          <button
            key={opt.value}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(opt.value)}
            className={cn(
              "group relative overflow-hidden rounded-2xl border bg-surface px-4 py-3.5 text-left shadow-hairline transition-[border-color,box-shadow,transform] duration-150 hover:-translate-y-px hover:shadow-panel focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-verdigris",
              active ? "border-transparent shadow-panel" : "border-line/90",
            )}
            style={
              active
                ? { boxShadow: `0 0 0 1.5px ${accent}, 0 10px 28px -16px rgb(15 30 46 / 0.2)` }
                : undefined
            }
          >
            <span className="flex items-center gap-2 text-xs font-medium text-ink-3">
              <span
                className="size-2 rounded-full"
                style={{ backgroundColor: accent }}
                aria-hidden="true"
              />
              {opt.label}
            </span>
            <span className="mt-1.5 block font-display text-[1.75rem] leading-none font-semibold text-ink tabular">
              {isLoading ? "–" : (counts[opt.value] ?? 0)}
            </span>
          </button>
        );
      })}
    </div>
  );
}

function AnomalyCard({
  anomaly,
  onInvestigate,
}: {
  anomaly: AnomalyAlertItem;
  onInvestigate: (anomaly: AnomalyAlertItem) => void;
}): React.ReactElement {
  const accent = severityAccent(anomaly.severity);
  return (
    <Card className="relative flex flex-col overflow-hidden transition-shadow duration-200 hover:shadow-lift">
      <span
        className="absolute inset-x-0 top-0 h-[3px]"
        style={{ backgroundColor: accent }}
        aria-hidden="true"
      />
      <div className="flex items-start justify-between gap-4 px-5 pt-5 sm:px-6">
        <div className="min-w-0 space-y-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant={severityBadgeVariant(anomaly.severity)} dot>
              {toSentenceCase(anomaly.severity)}
            </Badge>
            <Badge variant="outline">{anomaly.region_code}</Badge>
            <Badge variant="secondary">
              <CalendarDays aria-hidden="true" />
              {anomaly.anomaly_date}
            </Badge>
          </div>
          <h3 className="font-display text-[1.0625rem] leading-snug font-semibold text-ink">
            {anomaly.dimension_label}
          </h3>
          <p className="text-xs text-ink-3">
            {formatColumnHeader(anomaly.metric_name)}
          </p>
        </div>
        <div className="shrink-0 text-right">
          <p className="text-xs text-ink-3">Z-score</p>
          <p className="font-display text-[1.5rem] leading-tight font-semibold text-ink tabular">
            {anomaly.z_score.toFixed(2)}
          </p>
        </div>
      </div>

      <div className="flex flex-1 flex-col gap-4 px-5 pt-4 pb-5 sm:px-6">
        <DeviationGauge
          observed={anomaly.observed_value}
          mean={anomaly.baseline_mean}
          stddev={anomaly.baseline_stddev}
          accentColor={accent}
          className="rounded-xl border border-line/70 bg-surface-sunken/50 px-3.5 pt-2 pb-3"
        />
        <p className="text-[0.875rem] leading-relaxed text-ink-2">
          {anomaly.summary}
        </p>
        <div className="mt-auto flex flex-col gap-3 border-t border-line/70 pt-4 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-xs text-ink-3">
            <span className="text-ink-2">{toSentenceCase(anomaly.status)}</span>
            <span className="text-ink-4"> · </span>
            detected {new Date(anomaly.detected_at).toLocaleString()}
          </p>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => onInvestigate(anomaly)}
            className="shrink-0"
          >
            <SearchCheck aria-hidden="true" />
            Investigate in Copilot
          </Button>
        </div>
      </div>
    </Card>
  );
}

export function AnomaliesPanel(): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const investigateAnomaly = useCockpitStore((s) => s.investigateAnomaly);
  const queryClient = useQueryClient();

  const [lastScanResult, setLastScanResult] =
    useState<AnomalyScanResponse | null>(null);
  const [severityFilter, setSeverityFilter] = useState<string>("ALL");

  const anomaliesQuery = useAnomalies(activePersona);

  const isReadOnlyAuditor = activePersona === "Auditor_RO";

  const scanMutation = useMutation({
    mutationFn: () =>
      scanAnomalies(activePersona, {
        z_threshold: 3.0,
        window_days: 30,
        generate_narratives: false,
        persist: !isReadOnlyAuditor,
      }),
    onSuccess: (result) => {
      setLastScanResult(result);
      if (!isReadOnlyAuditor) {
        void queryClient.invalidateQueries({
          queryKey: ["anomalies", activePersona],
        });
      }
    },
  });

  const resetScanMutation = scanMutation.reset;
  useEffect(() => {
    setLastScanResult(null);
    resetScanMutation();
  }, [activePersona, resetScanMutation]);

  const allItems: AnomalyAlertItem[] = anomaliesQuery.data?.items ?? [];
  const filteredItems =
    severityFilter === "ALL"
      ? allItems
      : allItems.filter(
          (item) => item.severity.toUpperCase() === severityFilter,
        );

  const counts: Record<string, number> = { ALL: allItems.length };
  for (const item of allItems) {
    const key = item.severity.toUpperCase();
    counts[key] = (counts[key] ?? 0) + 1;
  }

  const scope = formatRegionList(anomaliesQuery.data?.allowed_regions ?? activePersona);

  return (
    <div className="space-y-6 lg:space-y-8">
      <PageHeader
        icon={Radar}
        title="Anomalies"
        description={
          <>
            Rolling 30-day z-score alerts, limited to the regions you can see:{" "}
            <span className="font-medium text-ink-2">{scope}</span>.
          </>
        }
        actions={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => void anomaliesQuery.refetch()}
              disabled={anomaliesQuery.isFetching}
            >
              <RefreshCw
                className={cn(anomaliesQuery.isFetching && "animate-spin")}
                aria-hidden="true"
              />
              Refresh
            </Button>
            <Button
              type="button"
              onClick={() => scanMutation.mutate()}
              disabled={scanMutation.isPending}
            >
              {scanMutation.isPending ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <Radar aria-hidden="true" />
              )}
              {scanMutation.isPending
                ? "Scanning warehouse…"
                : isReadOnlyAuditor
                  ? "Run read-only scan"
                  : "Run 30-day scan"}
            </Button>
          </>
        }
      />

      {/* Scan summary */}
      {scanMutation.isError ? (
        <ErrorState
          title="The scan didn't finish"
          message={
            scanMutation.error instanceof Error
              ? scanMutation.error.message
              : "Unable to complete anomaly scan."
          }
          onRetry={() => scanMutation.mutate()}
          isRetrying={scanMutation.isPending}
        />
      ) : (
        lastScanResult && (
          <div
            role="status"
            className="flex flex-col gap-3 rounded-xl border border-verdigris/20 bg-verdigris-soft/60 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between"
          >
            <div className="flex items-start gap-3 text-[0.8125rem] text-verdigris-ink">
              <CheckCircle2 className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <p>
                Scanned{" "}
                <strong className="font-semibold">
                  {lastScanResult.scanned_regions.join(", ")}
                </strong>{" "}
                over {lastScanResult.window_days} days at z ≥{" "}
                {lastScanResult.z_threshold}. Found{" "}
                <strong className="font-semibold">
                  {lastScanResult.detected_count}
                </strong>{" "}
                anomalies, {lastScanResult.persisted_count} saved.
              </p>
            </div>
            <Badge variant="success" className="self-start sm:self-auto">
              Scan complete
            </Badge>
          </div>
        )
      )}

      <SeverityFilterTiles
        value={severityFilter}
        onChange={setSeverityFilter}
        counts={counts}
        isLoading={anomaliesQuery.isPending}
      />

      {/* Anomaly cards */}
      {anomaliesQuery.isPending ? (
        <div className="grid gap-5 xl:grid-cols-2">
          {[1, 2, 3, 4].map((i) => (
            <Skeleton key={i} className="h-[22rem] rounded-panel" />
          ))}
        </div>
      ) : anomaliesQuery.isError ? (
        <ErrorState
          title="Couldn't load anomalies"
          message={
            anomaliesQuery.error instanceof Error
              ? anomaliesQuery.error.message
              : "Unexpected API error."
          }
          onRetry={() => void anomaliesQuery.refetch()}
          isRetrying={anomaliesQuery.isFetching}
        />
      ) : filteredItems.length === 0 ? (
        <EmptyState
          icon={SearchX}
          title={
            allItems.length === 0
              ? "No anomalies in your scope"
              : `No ${severityFilter.toLowerCase()} anomalies`
          }
          description={
            allItems.length === 0
              ? "Run a 30-day scan to check the warehouse now, or switch persona to inspect other regions."
              : "Choose another severity above to see the remaining alerts."
          }
          action={
            allItems.length === 0 ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => scanMutation.mutate()}
                disabled={scanMutation.isPending}
              >
                <Radar aria-hidden="true" />
                Run scan
              </Button>
            ) : (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setSeverityFilter("ALL")}
              >
                Show all alerts
              </Button>
            )
          }
        />
      ) : (
        <div className="grid gap-5 xl:grid-cols-2">
          {filteredItems.map((anomaly) => (
            <AnomalyCard
              key={anomaly.alert_id}
              anomaly={anomaly}
              onInvestigate={investigateAnomaly}
            />
          ))}
        </div>
      )}
    </div>
  );
}
