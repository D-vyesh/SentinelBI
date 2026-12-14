/**
 * Purpose:
 *   Proactive Anomalies Panel displaying RLS-scoped statistical Z-Score alerts,
 *   live 30-day Z-Score scan trigger, and one-click Copilot root-cause drilldown.
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Radar,
  RefreshCw,
  SearchCheck,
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
import { fetchAnomalies, scanAnomalies } from "@/lib/api";
import { useCockpitStore } from "@/stores/cockpitStore";
import type { AnomalyAlertItem, AnomalyScanResponse } from "@/types/api";

function severityVariant(
  severity: string,
): "destructive" | "warning" | "info" | "outline" {
  const upper = severity.toUpperCase();
  if (upper === "CRITICAL") return "destructive";
  if (upper === "HIGH") return "warning";
  if (upper === "MEDIUM") return "info";
  return "outline";
}

function formatMetricValue(val: number): string {
  if (!Number.isFinite(val)) return "—";
  return val.toLocaleString(undefined, {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  });
}

export function AnomaliesPanel(): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const investigateAnomaly = useCockpitStore((s) => s.investigateAnomaly);
  const queryClient = useQueryClient();

  const [lastScanResult, setLastScanResult] =
    useState<AnomalyScanResponse | null>(null);
  const [severityFilter, setSeverityFilter] = useState<string>("ALL");

  const anomaliesQuery = useQuery({
    queryKey: ["anomalies", activePersona],
    queryFn: () => fetchAnomalies(activePersona),
    retry: 1,
  });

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

  return (
    <div className="space-y-6">
      {/* Header & Controls */}
      <Card>
        <CardHeader>
          <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
            <div className="space-y-1">
              <CardTitle className="flex items-center gap-2 text-lg">
                <AlertTriangle
                  className="h-5 w-5 text-amber-600"
                  aria-hidden="true"
                />
                Proactive Statistical Anomalies
              </CardTitle>
              <CardDescription>
                30-day rolling Z-Score anomaly detection strictly scoped to your
                active FORCE RLS regions (
                <span className="font-mono font-medium text-foreground">
                  {anomaliesQuery.data?.allowed_regions ?? activePersona}
                </span>
                ).
              </CardDescription>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Filter anomalies by severity"
                value={severityFilter}
                onChange={(e) => setSeverityFilter(e.target.value)}
                className="h-9 rounded-md border border-border bg-background px-3 text-xs font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <option value="ALL">All Severities ({allItems.length})</option>
                <option value="CRITICAL">CRITICAL</option>
                <option value="HIGH">HIGH</option>
                <option value="MEDIUM">MEDIUM</option>
              </select>

              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void anomaliesQuery.refetch()}
                disabled={anomaliesQuery.isFetching}
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${
                    anomaliesQuery.isFetching ? "animate-spin" : ""
                  }`}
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
                  <Loader2
                    className="h-4 w-4 animate-spin"
                    aria-hidden="true"
                  />
                ) : (
                  <Radar className="h-4 w-4" aria-hidden="true" />
                )}
                {scanMutation.isPending
                  ? "Scanning Warehouse..."
                  : isReadOnlyAuditor
                    ? "Run Read-Only Z-Score Scan"
                    : "Run 30-Day Z-Score Scan"}
              </Button>
            </div>
          </div>
        </CardHeader>

        {/* Scan Summary Banner */}
        {(lastScanResult || scanMutation.isError) && (
          <CardContent className="pt-0">
            {scanMutation.isError ? (
              <div
                role="alert"
                className="rounded-md border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900"
              >
                Scan failed:{" "}
                {scanMutation.error instanceof Error
                  ? scanMutation.error.message
                  : "Unable to complete anomaly scan."}
              </div>
            ) : (
              lastScanResult && (
                <div
                  role="status"
                  className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-emerald-200 bg-emerald-50/60 px-4 py-3 text-xs text-emerald-950"
                >
                  <div className="flex items-center gap-2">
                    <CheckCircle2
                      className="h-4 w-4 text-emerald-700"
                      aria-hidden="true"
                    />
                    <span>
                      Scanned{" "}
                      <strong className="font-mono">
                        {lastScanResult.scanned_regions.join(", ")}
                      </strong>{" "}
                      over {lastScanResult.window_days} days (z &ge;{" "}
                      {lastScanResult.z_threshold}): detected{" "}
                      <strong>{lastScanResult.detected_count}</strong> anomalies
                      ({lastScanResult.persisted_count} persisted).
                    </span>
                  </div>
                  <Badge variant="success">Scan Complete</Badge>
                </div>
              )
            )}
          </CardContent>
        )}
      </Card>

      {/* Anomaly Cards Grid */}
      {anomaliesQuery.isPending ? (
        <div className="grid gap-4 md:grid-cols-2">
          {[1, 2, 3, 4].map((i) => (
            <div
              key={i}
              className="h-52 animate-pulse rounded-lg border border-border bg-muted/50"
            />
          ))}
        </div>
      ) : anomaliesQuery.isError ? (
        <Card>
          <CardContent className="py-10 text-center text-sm text-rose-700">
            Failed to load anomalies:{" "}
            {anomaliesQuery.error instanceof Error
              ? anomaliesQuery.error.message
              : "Unexpected API error."}
          </CardContent>
        </Card>
      ) : filteredItems.length === 0 ? (
        <Card className="border-dashed">
          <CardContent className="flex flex-col items-center justify-center gap-2 py-12 text-center">
            <Activity
              className="h-8 w-8 text-muted-foreground"
              aria-hidden="true"
            />
            <h2 className="text-sm font-semibold text-foreground">
              No Anomaly Alerts Found
            </h2>
            <p className="max-w-md text-xs text-muted-foreground">
              Run a 30-Day Z-Score Scan above or switch personas in the Top
              Governance Bar to inspect regional alerts.
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {filteredItems.map((anomaly) => (
            <Card key={anomaly.alert_id} className="flex flex-col justify-between">
              <CardHeader className="pb-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge variant={severityVariant(anomaly.severity)}>
                      {anomaly.severity}
                    </Badge>
                    <Badge variant="outline" className="font-mono">
                      {anomaly.region_code}
                    </Badge>
                    <Badge variant="secondary" className="font-mono">
                      {anomaly.anomaly_date}
                    </Badge>
                  </div>
                  <Badge variant="outline" className="font-mono font-semibold">
                    z-score: {anomaly.z_score.toFixed(2)}
                  </Badge>
                </div>
                <CardTitle className="pt-2 text-base">
                  {anomaly.dimension_label} — {anomaly.metric_name}
                </CardTitle>
                <CardDescription className="text-xs">
                  Status: <span className="capitalize">{anomaly.status}</span> ·
                  Detected {new Date(anomaly.detected_at).toLocaleString()}
                </CardDescription>
              </CardHeader>

              <CardContent className="flex flex-1 flex-col justify-between space-y-4">
                <div className="space-y-3">
                  {/* Observed vs Baseline Strip */}
                  <div className="grid grid-cols-2 gap-3 rounded-md border border-border bg-muted/30 p-3 text-xs">
                    <div>
                      <p className="text-muted-foreground">Observed Value</p>
                      <p className="mt-0.5 font-mono text-base font-bold text-foreground">
                        {formatMetricValue(anomaly.observed_value)}
                      </p>
                    </div>
                    <div>
                      <p className="text-muted-foreground">
                        Baseline (Mean &plusmn; StdDev)
                      </p>
                      <p className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                        {formatMetricValue(anomaly.baseline_mean)} &plusmn;{" "}
                        {formatMetricValue(anomaly.baseline_stddev)}
                      </p>
                    </div>
                  </div>

                  {/* Narrative */}
                  <p className="text-sm leading-relaxed text-foreground">
                    {anomaly.summary}
                  </p>
                </div>

                <Button
                  type="button"
                  onClick={() => investigateAnomaly(anomaly)}
                  className="w-full"
                >
                  <SearchCheck className="h-4 w-4" aria-hidden="true" />
                  Investigate in Copilot
                </Button>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
