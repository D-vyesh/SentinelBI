/**
 * Purpose:
 *   Live 7-Node LangGraph Stage Stepper rendering `pending`, `running`,
 *   `completed`, and `blocked` execution statuses with hover/detail context.
 */
import { CheckCircle2, Circle, Loader2, ShieldAlert } from "lucide-react";

import { cn } from "@/lib/utils";
import type { StageStateItem, StageStatus } from "@/types/sse";

interface StageStepperProps {
  stages: StageStateItem[];
  isStreaming: boolean;
}

function getStatusStyles(status: StageStatus): {
  ring: string;
  text: string;
  connector: string;
} {
  switch (status) {
    case "completed":
      return {
        ring: "border-emerald-300 bg-emerald-50 text-emerald-700",
        text: "text-emerald-800",
        connector: "bg-emerald-300",
      };
    case "running":
      return {
        ring: "border-sky-400 bg-sky-50 text-sky-700",
        text: "text-sky-900 font-semibold",
        connector: "bg-sky-300",
      };
    case "blocked":
      return {
        ring: "border-rose-300 bg-rose-50 text-rose-700",
        text: "text-rose-800 font-semibold",
        connector: "bg-rose-300",
      };
    case "pending":
    default:
      return {
        ring: "border-border bg-muted/60 text-muted-foreground",
        text: "text-muted-foreground",
        connector: "bg-border",
      };
  }
}

function StageIcon({
  status,
  isStreaming,
}: {
  status: StageStatus;
  isStreaming: boolean;
}): React.ReactElement {
  switch (status) {
    case "completed":
      return <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />;
    case "running":
      return (
        <Loader2
          className={cn("h-3.5 w-3.5", isStreaming && "animate-spin")}
          aria-hidden="true"
        />
      );
    case "blocked":
      return <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />;
    case "pending":
    default:
      return <Circle className="h-3 w-3" aria-hidden="true" />;
  }
}

export function StageStepper({
  stages,
  isStreaming,
}: StageStepperProps): React.ReactElement {
  const activeDetail =
    stages.find((s) => s.status === "running")?.detail ??
    stages.find((s) => s.status === "blocked")?.detail ??
    [...stages].reverse().find((s) => s.detail)?.detail;

  return (
    <div
      className="rounded-lg border border-border bg-muted/30 p-3"
      aria-label="LangGraph execution pipeline progress"
    >
      <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
        {stages.map((item, idx) => {
          const styles = getStatusStyles(item.status);
          return (
            <li
              key={item.stage}
              title={item.detail ?? `${item.label}: ${item.status}`}
              className="relative flex flex-col gap-1"
            >
              <div className="flex items-center gap-1.5">
                <span
                  className={cn(
                    "inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs transition-colors",
                    styles.ring,
                  )}
                >
                  <StageIcon status={item.status} isStreaming={isStreaming} />
                </span>
                {idx < stages.length - 1 && (
                  <span
                    className={cn(
                      "hidden h-0.5 flex-1 rounded-full lg:block",
                      styles.connector,
                    )}
                    aria-hidden="true"
                  />
                )}
              </div>
              <div className="min-w-0">
                <p className={cn("truncate text-[11px] leading-tight", styles.text)}>
                  {item.shortLabel}
                </p>
                <p className="truncate text-[10px] capitalize text-muted-foreground">
                  {item.status}
                </p>
              </div>
            </li>
          );
        })}
      </ol>

      {activeDetail && (
        <p
          className="mt-2.5 border-t border-border/60 pt-2 text-xs text-muted-foreground"
          aria-live="polite"
        >
          <span className="font-medium text-foreground">Stage detail:</span>{" "}
          {activeDetail}
        </p>
      )}
    </div>
  );
}
