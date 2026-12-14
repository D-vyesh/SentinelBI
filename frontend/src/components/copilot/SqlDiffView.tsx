/**
 * Purpose:
 *   Line-level SQL rewrite diff (Original vs FinOps-optimized) rendered on a dark
 *   code surface with +/- gutters. Shared by the Answer Card and the SQL drawer.
 */
import { useMemo } from "react";

import { computeSqlLineDiff } from "@/lib/chartBuilder";
import { cn } from "@/lib/utils";

interface SqlDiffViewProps {
  originalSql: string;
  optimizedSql: string;
  className?: string;
  maxHeightClassName?: string;
}

export function SqlDiffView({
  originalSql,
  optimizedSql,
  className,
  maxHeightClassName = "max-h-[26rem]",
}: SqlDiffViewProps): React.ReactElement {
  const lines = useMemo(
    () => computeSqlLineDiff(originalSql, optimizedSql),
    [originalSql, optimizedSql],
  );
  const removed = lines.filter((l) => l.kind === "removed").length;
  const added = lines.filter((l) => l.kind === "added").length;

  return (
    <div
      className={cn(
        "overflow-hidden rounded-xl bg-code shadow-[inset_0_0_0_1px_rgb(255_255_255/0.06),0_10px_30px_-18px_rgb(12_26_40/0.8)]",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-3 border-b border-white/8 px-4 py-2.5 text-xs">
        <span className="font-medium text-white/70">Rewrite diff</span>
        <span className="flex items-center gap-3 font-mono text-[0.6875rem]">
          <span className="text-[#ff9fb1]">−{removed} removed</span>
          <span className="text-[#7fe3cf]">+{added} added</span>
        </span>
      </div>
      <div
        className={cn(
          "scroll-thin overflow-auto py-2 font-mono text-[0.75rem] leading-relaxed",
          maxHeightClassName,
        )}
        role="region"
        aria-label="SQL rewrite diff"
        tabIndex={0}
      >
        <div className="min-w-max">
          {lines.map((line, idx) => (
            <div
              key={`${idx}-${line.kind}`}
              className={cn(
                "flex gap-3 px-4",
                line.kind === "context" && "text-[#c9d4df]",
                line.kind === "removed" &&
                  "bg-[#e14863]/14 text-[#ffc2cd] shadow-[inset_2px_0_0_#e14863]",
                line.kind === "added" &&
                  "bg-[#2dbeaa]/14 text-[#aef3e4] shadow-[inset_2px_0_0_#2dbeaa]",
              )}
            >
              <span className="w-8 shrink-0 text-right text-white/25 select-none tabular">
                {idx + 1}
              </span>
              <span
                className={cn(
                  "w-3 shrink-0 select-none",
                  line.kind === "removed" && "text-[#ff8ea3]",
                  line.kind === "added" && "text-[#6fe0c8]",
                )}
                aria-hidden="true"
              >
                {line.kind === "removed" ? "−" : line.kind === "added" ? "+" : " "}
              </span>
              <span className="sr-only">
                {line.kind === "removed"
                  ? "Removed: "
                  : line.kind === "added"
                    ? "Added: "
                    : ""}
              </span>
              <span className="whitespace-pre">{line.text || " "}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
