/**
 * Purpose:
 *   Compact Proactive Anomalies Quick-Rail inside the Copilot Workspace so executives
 *   have one-click anomaly investigation without leaving their conversational workflow.
 *
 * Variants:
 *   - `rail`: vertical watchlist beside the conversation (≥ xl).
 *   - `strip`: horizontally scrolling cards under the composer (< xl).
 */
import { ArrowUpRight, Radar, SearchCheck } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ErrorState, Skeleton } from "@/components/ui/state";
import { useAnomalies } from "@/hooks/useCockpitQueries";
import { formatColumnHeader } from "@/lib/chartBuilder";
import { severityAccent, severityBadgeVariant, toSentenceCase } from "@/lib/severity";
import { cn, formatRegionList } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";
import type { AnomalyAlertItem } from "@/types/api";

interface AnomaliesQuickRailProps {
  onInvestigate: (anomaly: AnomalyAlertItem) => void;
  variant?: "rail" | "strip";
}

function AnomalyItem({
  item,
  onInvestigate,
  className,
}: {
  item: AnomalyAlertItem;
  onInvestigate: (anomaly: AnomalyAlertItem) => void;
  className?: string;
}): React.ReactElement {
  return (
    <article
      className={cn(
        "relative flex flex-col gap-2.5 overflow-hidden rounded-xl border border-line/90 bg-surface p-3.5 pl-4 transition-[border-color,box-shadow] duration-150 hover:border-line-strong hover:shadow-panel",
        className,
      )}
    >
      <span
        className="absolute inset-y-0 left-0 w-[3px]"
        style={{ backgroundColor: severityAccent(item.severity) }}
        aria-hidden="true"
      />
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <Badge variant={severityBadgeVariant(item.severity)}>
            {toSentenceCase(item.severity)}
          </Badge>
          <Badge variant="outline">{item.region_code}</Badge>
        </div>
        <span className="text-xs text-ink-3 tabular" title="Z-score">
          z <span className="font-semibold text-ink">{item.z_score.toFixed(2)}</span>
        </span>
      </div>
      <div className="min-w-0">
        <p className="line-clamp-2 text-[0.8125rem] leading-snug font-semibold text-ink">
          {item.dimension_label}
        </p>
        <p className="mt-0.5 truncate text-xs text-ink-3">
          {formatColumnHeader(item.metric_name)}
        </p>
        <p className="mt-1.5 line-clamp-2 text-xs leading-relaxed text-ink-2">
          {item.summary}
        </p>
      </div>
      <Button
        type="button"
        variant="secondary"
        size="sm"
        onClick={() => onInvestigate(item)}
        className="mt-auto w-full"
      >
        <SearchCheck aria-hidden="true" />
        Investigate in Copilot
      </Button>
    </article>
  );
}

export function AnomaliesQuickRail({
  onInvestigate,
  variant = "rail",
}: AnomaliesQuickRailProps): React.ReactElement | null {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const setActiveTab = useCockpitStore((s) => s.setActiveTab);

  const anomaliesQuery = useAnomalies(activePersona);
  const allItems = anomaliesQuery.data?.items ?? [];
  const items = allItems.slice(0, 4);
  const scope = formatRegionList(anomaliesQuery.data?.allowed_regions ?? activePersona);

  if (variant === "strip") {
    if (anomaliesQuery.isPending || anomaliesQuery.isError || items.length === 0) {
      return null;
    }
    return (
      <section aria-label="Proactive anomalies" className="space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-[0.8125rem] font-semibold text-ink">
            <Radar className="size-4 text-warning" aria-hidden="true" />
            Anomalies in your scope
            <span className="font-normal text-ink-3 tabular">({allItems.length})</span>
          </h2>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => setActiveTab("anomalies")}
          >
            View all
            <ArrowUpRight aria-hidden="true" />
          </Button>
        </div>
        <div className="scrollbar-none -mx-4 flex snap-x snap-mandatory scroll-px-4 gap-3 overflow-x-auto px-4 pb-1 sm:-mx-6 sm:scroll-px-6 sm:px-6">
          {items.map((item) => (
            <AnomalyItem
              key={item.alert_id}
              item={item}
              onInvestigate={onInvestigate}
              className="w-[17.5rem] shrink-0 snap-start"
            />
          ))}
        </div>
      </section>
    );
  }

  return (
    <Card className="overflow-hidden">
      <div className="flex items-start justify-between gap-2 border-b border-line/80 px-4 pt-4 pb-3.5">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 text-[0.875rem] font-semibold text-ink">
            <span className="inline-flex size-7 items-center justify-center rounded-lg bg-warning-soft text-warning ring-1 ring-warning/20">
              <Radar className="size-3.5" aria-hidden="true" />
            </span>
            Proactive anomalies
          </h2>
          <p className="mt-1.5 truncate text-xs text-ink-3" title={scope}>
            Scoped to {scope}
          </p>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setActiveTab("anomalies")}
          className="-mr-1.5 shrink-0"
        >
          View all
          <ArrowUpRight aria-hidden="true" />
        </Button>
      </div>

      <div className="space-y-2.5 p-3">
        {anomaliesQuery.isPending ? (
          [1, 2, 3].map((i) => <Skeleton key={i} className="h-36" />)
        ) : anomaliesQuery.isError ? (
          <ErrorState
            title="Couldn't load anomalies"
            message="Open the Anomalies view to run a live scan."
            onRetry={() => void anomaliesQuery.refetch()}
            isRetrying={anomaliesQuery.isFetching}
            className="flex-col items-stretch sm:flex-col sm:items-stretch"
          />
        ) : items.length === 0 ? (
          <p className="rounded-xl border border-dashed border-line-strong/80 px-4 py-6 text-center text-xs leading-relaxed text-ink-3">
            No active anomalies in your scope.
          </p>
        ) : (
          items.map((item) => (
            <AnomalyItem
              key={item.alert_id}
              item={item}
              onInvestigate={onInvestigate}
            />
          ))
        )}
      </div>
    </Card>
  );
}
