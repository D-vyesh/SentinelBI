/**
 * Purpose:
 *   Slide-over SQL & FinOps Diff Drawer showing Original SQL vs FinOps Optimized SQL,
 *   line-level diff highlighting, Subplans Removed, Estimated CU Saved %, and copy controls.
 */
import { useEffect, useMemo, useState } from "react";
import { Check, Copy, Cpu, Scissors, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { computeSqlLineDiff } from "@/lib/chartBuilder";
import { cn } from "@/lib/utils";
import type { CopilotTurn } from "@/stores/cockpitStore";

interface SqlFinOpsDrawerProps {
  turn: CopilotTurn | null;
  onClose: () => void;
}

export function SqlFinOpsDrawer({
  turn,
  onClose,
}: SqlFinOpsDrawerProps): React.ReactElement | null {
  const [copiedTarget, setCopiedTarget] = useState<
    "original" | "optimized" | null
  >(null);

  useEffect(() => {
    if (!turn) return;
    const handleKey = (e: KeyboardEvent): void => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [turn, onClose]);

  const diffLines = useMemo(() => {
    if (!turn?.sqlDiff) return [];
    return computeSqlLineDiff(
      turn.sqlDiff.original_sql,
      turn.sqlDiff.optimized_sql,
    );
  }, [turn]);

  if (!turn || !turn.sqlDiff) {
    return null;
  }

  const { original_sql, optimized_sql, subplans_removed, estimated_cu_saved_pct } =
    turn.sqlDiff;

  async function copySql(
    kind: "original" | "optimized",
    text: string,
  ): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedTarget(kind);
      setTimeout(() => setCopiedTarget(null), 1800);
    } catch {
      // Clipboard API unavailable in non-secure context.
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/40 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="sql-finops-drawer-title"
      onClick={onClose}
    >
      <div
        className="flex h-full w-full max-w-3xl flex-col border-l border-border bg-card shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Drawer Header */}
        <div className="flex items-start justify-between gap-4 border-b border-border px-6 py-4">
          <div className="space-y-1">
            <h2
              id="sql-finops-drawer-title"
              className="text-base font-semibold text-foreground"
            >
              Verified SQL &amp; FinOps Optimization Diff
            </h2>
            <p className="line-clamp-1 text-xs text-muted-foreground">
              Prompt: {turn.prompt}
            </p>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onClose}
            aria-label="Close SQL & FinOps drawer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>

        {/* FinOps KPI Banner */}
        <div className="grid grid-cols-2 gap-3 border-b border-border bg-muted/40 px-6 py-3">
          <div className="flex items-center gap-2.5 rounded-md border border-border bg-card px-3 py-2">
            <Scissors className="h-4 w-4 text-primary" aria-hidden="true" />
            <div>
              <p className="text-[11px] text-muted-foreground">
                Subplans Removed
              </p>
              <p className="font-mono text-sm font-semibold text-foreground">
                {subplans_removed}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2.5 rounded-md border border-border bg-card px-3 py-2">
            <Cpu className="h-4 w-4 text-emerald-700" aria-hidden="true" />
            <div>
              <p className="text-[11px] text-muted-foreground">
                Estimated CU Saved
              </p>
              <p className="font-mono text-sm font-semibold text-emerald-700">
                {estimated_cu_saved_pct.toFixed(1)}%
              </p>
            </div>
          </div>
        </div>

        {/* Drawer Body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
          {/* Unified Line-Level Diff */}
          <section aria-label="Line-level SQL diff">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Line-Level Rewrite Diff
              </h3>
              <Badge variant={subplans_removed > 0 ? "success" : "outline"}>
                {subplans_removed > 0
                  ? "SARGable FinOps Rewrite Applied"
                  : "Already Optimal"}
              </Badge>
            </div>
            <div className="overflow-x-auto rounded-md border border-border bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-100">
              {diffLines.map((line, idx) => (
                <div
                  key={`${idx}-${line.kind}`}
                  className={cn(
                    "flex gap-2 rounded-xs px-2 py-0.5",
                    line.kind === "removed" && "bg-rose-950/70 text-rose-200",
                    line.kind === "added" &&
                      "bg-emerald-950/70 text-emerald-200",
                  )}
                >
                  <span className="w-4 shrink-0 select-none opacity-75">
                    {line.kind === "removed"
                      ? "-"
                      : line.kind === "added"
                        ? "+"
                        : " "}
                  </span>
                  <span className="whitespace-pre">{line.text || " "}</span>
                </div>
              ))}
            </div>
          </section>

          {/* Side-by-Side Original vs Optimized */}
          <div className="grid gap-4 md:grid-cols-2">
            <section className="space-y-2">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Original SQL
                </h3>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void copySql("original", original_sql)}
                >
                  {copiedTarget === "original" ? (
                    <Check className="h-3.5 w-3.5 text-emerald-600" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                  {copiedTarget === "original" ? "Copied" : "Copy"}
                </Button>
              </div>
              <pre className="max-h-72 overflow-auto rounded-md border border-border bg-muted p-3 font-mono text-[11px] leading-relaxed text-foreground">
                {original_sql}
              </pre>
            </section>

            <section className="space-y-2">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  FinOps Optimized SQL
                </h3>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void copySql("optimized", optimized_sql)}
                >
                  {copiedTarget === "optimized" ? (
                    <Check className="h-3.5 w-3.5 text-emerald-600" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                  {copiedTarget === "optimized" ? "Copied" : "Copy"}
                </Button>
              </div>
              <pre className="max-h-72 overflow-auto rounded-md border border-emerald-200 bg-emerald-50/40 p-3 font-mono text-[11px] leading-relaxed text-foreground">
                {optimized_sql}
              </pre>
            </section>
          </div>
        </div>
      </div>
    </div>
  );
}
