/**
 * Purpose:
 *   Compact linear gauge showing where an anomaly's observed value falls relative to
 *   its baseline mean, the ±1σ band, and the ±3σ expected range.
 */
import { cn } from "@/lib/utils";

interface DeviationGaugeProps {
  observed: number;
  mean: number;
  stddev: number;
  accentColor: string;
  className?: string;
}

function formatValue(val: number): string {
  if (!Number.isFinite(val)) return "—";
  return val.toLocaleString(undefined, {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  });
}

export function DeviationGauge({
  observed,
  mean,
  stddev,
  accentColor,
  className,
}: DeviationGaugeProps): React.ReactElement | null {
  if (![observed, mean, stddev].every(Number.isFinite)) return null;

  const sd = Math.abs(stddev);
  const rawLo = Math.min(mean - 3 * sd, observed);
  const rawHi = Math.max(mean + 3 * sd, observed);
  const span = rawHi - rawLo || Math.abs(mean) || 1;
  const lo = rawLo - span * 0.06;
  const hi = rawHi + span * 0.06;
  const pct = (v: number): number =>
    Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));

  const meanPct = pct(mean);
  const obsPct = pct(observed);
  const band1 = { left: pct(mean - sd), right: pct(mean + sd) };
  const band3 = { left: pct(mean - 3 * sd), right: pct(mean + 3 * sd) };
  const observedIsRight = obsPct >= meanPct;

  return (
    <div className={cn("space-y-2", className)}>
      <div
        className="relative h-9"
        role="img"
        aria-label={`Observed ${formatValue(observed)} against a baseline of ${formatValue(mean)} plus or minus ${formatValue(sd)}`}
      >
        {/* Track */}
        <div className="absolute inset-x-0 top-1/2 h-2 -translate-y-1/2 rounded-full bg-surface-sunken ring-1 ring-line ring-inset" />
        {/* Expected range (±3σ) */}
        <div
          className="absolute top-1/2 h-2 -translate-y-1/2 rounded-full bg-verdigris/15"
          style={{
            left: `${band3.left}%`,
            width: `${Math.max(0.8, band3.right - band3.left)}%`,
          }}
        />
        {/* ±1σ band */}
        <div
          className="absolute top-1/2 h-2 -translate-y-1/2 rounded-full bg-verdigris/45"
          style={{
            left: `${band1.left}%`,
            width: `${Math.max(0.6, band1.right - band1.left)}%`,
          }}
        />
        {/* Mean tick */}
        <div
          className="absolute top-1/2 h-4 w-[2px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-verdigris-ink"
          style={{ left: `${meanPct}%` }}
        />
        {/* Distance between mean and observed */}
        <div
          className="absolute top-1/2 h-[2px] -translate-y-1/2 opacity-60"
          style={{
            left: `${Math.min(meanPct, obsPct)}%`,
            width: `${Math.abs(obsPct - meanPct)}%`,
            backgroundImage: `repeating-linear-gradient(90deg, ${accentColor} 0 4px, transparent 4px 7px)`,
          }}
        />
        {/* Observed marker */}
        <div
          className="absolute top-1/2 size-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-[3px] ring-white shadow-[0_1px_4px_rgb(15_30_46/0.35)]"
          style={{ left: `${obsPct}%`, backgroundColor: accentColor }}
        />
      </div>
      <div
        className={cn(
          "flex items-start justify-between gap-3 text-xs",
          !observedIsRight && "flex-row-reverse",
        )}
      >
        <div className={cn(!observedIsRight && "text-right")}>
          <p className="text-ink-3">Baseline</p>
          <p className="font-medium text-ink tabular">
            {formatValue(mean)}
            <span className="font-normal text-ink-3"> ± {formatValue(sd)}</span>
          </p>
        </div>
        <div className={cn(observedIsRight && "text-right")}>
          <p className="text-ink-3">Observed</p>
          <p className="font-display text-base leading-tight font-semibold text-ink tabular">
            {formatValue(observed)}
          </p>
        </div>
      </div>
    </div>
  );
}
