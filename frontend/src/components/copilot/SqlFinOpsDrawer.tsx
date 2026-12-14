/**
 * Purpose:
 *   Slide-over SQL & FinOps Diff Drawer showing Original SQL vs FinOps Optimized SQL,
 *   line-level diff highlighting, Subplans Removed, Estimated CU Saved %, and copy controls.
 *
 * Accessibility:
 *   Built on the Radix Dialog sheet: focus is trapped while open, page scroll is
 *   locked, Escape and overlay clicks close it, and focus returns to the trigger.
 */
import { useState } from "react";
import { Cpu, Scissors } from "lucide-react";

import { SqlDiffView } from "@/components/copilot/SqlDiffView";
import { Badge } from "@/components/ui/badge";
import { CopyButton } from "@/components/ui/copy-button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetTitle,
} from "@/components/ui/sheet";
import type { CopilotTurn } from "@/stores/cockpitStore";

interface SqlFinOpsDrawerProps {
  turn: CopilotTurn | null;
  onClose: () => void;
}

function SqlPane({
  title,
  sql,
  copyLabel,
  tone,
}: {
  title: string;
  sql: string;
  copyLabel: string;
  tone: "original" | "optimized";
}): React.ReactElement {
  return (
    <section className="min-w-0 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-[0.8125rem] font-semibold text-ink">
          <span
            className={
              tone === "optimized"
                ? "size-2 rounded-full bg-verdigris"
                : "size-2 rounded-full bg-ink-4"
            }
            aria-hidden="true"
          />
          {title}
        </h3>
        <CopyButton value={sql} label={copyLabel} showText variant="outline" />
      </div>
      <pre
        className={
          tone === "optimized"
            ? "scroll-thin max-h-80 overflow-auto rounded-xl border border-verdigris/20 bg-verdigris-soft/45 p-3.5 font-mono text-[0.75rem] leading-relaxed text-ink"
            : "scroll-thin max-h-80 overflow-auto rounded-xl border border-line bg-surface-sunken p-3.5 font-mono text-[0.75rem] leading-relaxed text-ink"
        }
        tabIndex={0}
      >
        {sql}
      </pre>
    </section>
  );
}

export function SqlFinOpsDrawer({
  turn,
  onClose,
}: SqlFinOpsDrawerProps): React.ReactElement | null {
  // Keep the last opened turn rendered while the sheet animates closed.
  const [renderedTurn, setRenderedTurn] = useState<CopilotTurn | null>(turn);
  if (turn && turn !== renderedTurn) {
    setRenderedTurn(turn);
  }

  const isOpen = Boolean(turn?.sqlDiff);
  const shown = turn ?? renderedTurn;

  if (!shown || !shown.sqlDiff) {
    return null;
  }

  const {
    original_sql,
    optimized_sql,
    subplans_removed,
    estimated_cu_saved_pct,
  } = shown.sqlDiff;
  const savedPct = Math.max(0, Math.min(100, estimated_cu_saved_pct));

  return (
    <Sheet
      open={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <SheetContent closeLabel="Close SQL & FinOps drawer">
        {/* Header */}
        <div className="border-b border-line pt-5 pr-16 pb-4 pl-5 sm:pl-6">
          <SheetTitle className="font-display text-[1.25rem] font-semibold text-ink">
            SQL &amp; FinOps diff
          </SheetTitle>
          <SheetDescription className="mt-1 line-clamp-2 text-[0.8125rem] text-ink-3">
            {shown.prompt}
          </SheetDescription>
        </div>

        {/* FinOps summary */}
        <div className="grid gap-3 border-b border-line bg-surface-sunken/70 px-5 py-4 sm:grid-cols-2 sm:px-6">
          <div className="flex items-center gap-3 rounded-xl border border-line bg-surface px-4 py-3">
            <span className="inline-flex size-9 items-center justify-center rounded-lg bg-surface-sunken text-ink-2 ring-1 ring-line">
              <Scissors className="size-4" aria-hidden="true" />
            </span>
            <div>
              <p className="text-xs text-ink-3">Subplans removed</p>
              <p className="font-display text-xl leading-tight font-semibold text-ink tabular">
                {subplans_removed}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-3 rounded-xl border border-verdigris/20 bg-surface px-4 py-3">
            <span className="inline-flex size-9 items-center justify-center rounded-lg bg-verdigris-soft text-verdigris ring-1 ring-verdigris/15">
              <Cpu className="size-4" aria-hidden="true" />
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-xs text-ink-3">Estimated compute saved</p>
              <div className="flex items-center gap-3">
                <p className="font-display text-xl leading-tight font-semibold text-verdigris-ink tabular">
                  {estimated_cu_saved_pct.toFixed(1)}%
                </p>
                <span
                  className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-sunken ring-1 ring-line"
                  aria-hidden="true"
                >
                  <span
                    className="block h-full rounded-full bg-gradient-to-r from-verdigris to-[#22b3a6]"
                    style={{ width: `${savedPct}%` }}
                  />
                </span>
              </div>
            </div>
          </div>
        </div>

        {/* Body */}
        <div className="scroll-thin flex-1 space-y-6 overflow-y-auto px-5 py-5 sm:px-6">
          <section aria-label="Line-level SQL diff" className="space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-[0.8125rem] font-semibold text-ink">
                Line-level rewrite
              </h3>
              <Badge variant={subplans_removed > 0 ? "success" : "secondary"}>
                {subplans_removed > 0
                  ? "SARGable FinOps rewrite applied"
                  : "Already optimal"}
              </Badge>
            </div>
            <SqlDiffView
              originalSql={original_sql}
              optimizedSql={optimized_sql}
              maxHeightClassName="max-h-[22rem]"
            />
          </section>

          <div className="grid gap-5 lg:grid-cols-2">
            <SqlPane
              title="Original SQL"
              sql={original_sql}
              copyLabel="Copy original SQL"
              tone="original"
            />
            <SqlPane
              title="FinOps optimized SQL"
              sql={optimized_sql}
              copyLabel="Copy optimized SQL"
              tone="optimized"
            />
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
