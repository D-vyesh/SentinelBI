/**
 * Purpose:
 *   Compact Proactive Anomalies Quick-Rail inside the Copilot Workspace so executives
 *   have one-click anomaly investigation without leaving their conversational workflow.
 */
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowUpRight, SearchCheck } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { fetchAnomalies } from "@/lib/api";
import { useCockpitStore } from "@/stores/cockpitStore";
import type { AnomalyAlertItem } from "@/types/api";

function severityBadgeVariant(
  severity: string,
): "destructive" | "warning" | "info" | "outline" {
  const upper = severity.toUpperCase();
  if (upper === "CRITICAL") return "destructive";
  if (upper === "HIGH") return "warning";
  if (upper === "MEDIUM") return "info";
  return "outline";
}

interface AnomaliesQuickRailProps {
  onInvestigate: (anomaly: AnomalyAlertItem) => void;
}

export function AnomaliesQuickRail({
  onInvestigate,
}: AnomaliesQuickRailProps): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const setActiveTab = useCockpitStore((s) => s.setActiveTab);

  const anomaliesQuery = useQuery({
    queryKey: ["anomalies", activePersona],
    queryFn: () => fetchAnomalies(activePersona),
    retry: 1,
  });

  const items = anomaliesQuery.data?.items.slice(0, 4) ?? [];

  return (
    <Card className="h-fit">
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2 text-sm">
            <AlertTriangle
              className="h-4 w-4 text-amber-600"
              aria-hidden="true"
            />
            Proactive Anomalies
          </CardTitle>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => setActiveTab("anomalies")}
            className="h-7 px-2 text-xs"
          >
            View All
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
        <CardDescription className="text-xs">
          RLS-scoped alerts ({anomaliesQuery.data?.allowed_regions ?? activePersona})
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {anomaliesQuery.isPending ? (
          <div className="space-y-2">
            {[1, 2, 3].map((i) => (
              <div
                key={i}
                className="h-20 animate-pulse rounded-md bg-muted"
              />
            ))}
          </div>
        ) : anomaliesQuery.isError ? (
          <div className="rounded-md border border-border bg-muted/40 p-3 text-xs text-muted-foreground">
            Unable to load anomalies feed right now. Open the Anomalies tab to
            run a live Z-Score scan.
          </div>
        ) : items.length === 0 ? (
          <div className="rounded-md border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
            No active anomalies in your RLS scope.
          </div>
        ) : (
          items.map((item) => (
            <article
              key={item.alert_id}
              className="space-y-2 rounded-md border border-border bg-muted/20 p-3"
            >
              <div className="flex items-center justify-between gap-1.5">
                <div className="flex items-center gap-1.5">
                  <Badge variant={severityBadgeVariant(item.severity)}>
                    {item.severity}
                  </Badge>
                  <Badge variant="outline" className="font-mono text-[11px]">
                    {item.region_code}
                  </Badge>
                </div>
                <span className="font-mono text-[11px] font-semibold text-foreground">
                  z={item.z_score.toFixed(2)}
                </span>
              </div>
              <div>
                <p className="text-xs font-semibold text-foreground">
                  {item.dimension_label} · {item.metric_name}
                </p>
                <p className="mt-0.5 line-clamp-2 text-[11px] text-muted-foreground">
                  {item.summary}
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => onInvestigate(item)}
                className="w-full text-xs"
              >
                <SearchCheck className="h-3.5 w-3.5" aria-hidden="true" />
                Investigate in Copilot
              </Button>
            </article>
          ))
        )}
      </CardContent>
    </Card>
  );
}
