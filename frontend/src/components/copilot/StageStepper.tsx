/**
 * Purpose:
 *   Live 7-node LangGraph "chain of custody" track rendering `pending`, `running`,
 *   `completed`, and `blocked` execution statuses. The final audit checkpoint turns
 *   brass once the run is sealed in the ledger.
 *
 * Responsive:
 *   - ≥ sm: every checkpoint shows its short label.
 *   - < sm: labels collapse to dots; the active checkpoint is captioned below.
 *
 * A checkpoint still marked `running` after the stream has closed (network error,
 * user stop, upstream failure) is displayed as "halted" — a presentation-only
 * state; the store's stage data is left untouched.
 */
import { Check, CircleSlash, Fingerprint, Loader2, ShieldAlert } from "lucide-react";

import { STAGE_GUIDE } from "@/components/copilot/pipeline";
import { cn } from "@/lib/utils";
import type { StageStateItem, StageStatus } from "@/types/sse";

interface StageStepperProps {
  stages: StageStateItem[];
  isStreaming: boolean;
}

const AUDIT_STAGE_ID = "audit_and_cache";

type DisplayStatus = StageStatus | "halted";

function toDisplayStatus(status: StageStatus, isStreaming: boolean): DisplayStatus {
  return status === "running" && !isStreaming ? "halted" : status;
}

function nodeClasses(status: DisplayStatus, isSeal: boolean): string {
  switch (status) {
    case "completed":
      return isSeal
        ? "border-transparent bg-gradient-to-br from-[#d2a35a] to-[#9a6a22] text-white shadow-[0_0_0_4px_rgb(168_116_42/0.14),inset_0_1px_0_rgb(255_255_255/0.35)]"
        : "border-transparent bg-gradient-to-br from-[#16a196] to-verdigris text-white shadow-[inset_0_1px_0_rgb(255_255_255/0.3)]";
    case "running":
      return "border-verdigris bg-surface text-verdigris animate-pulse-ring";
    case "blocked":
      return "border-transparent bg-danger text-white shadow-[0_0_0_4px_rgb(194_51_77/0.14)]";
    case "halted":
      return "border-warning/70 bg-warning-soft text-warning-ink";
    case "pending":
    default:
      return "border-line-strong bg-surface text-ink-4";
  }
}

function NodeIcon({
  status,
  isSeal,
}: {
  status: DisplayStatus;
  isSeal: boolean;
}): React.ReactElement {
  switch (status) {
    case "completed":
      return isSeal ? (
        <Fingerprint className="size-3.5" aria-hidden="true" />
      ) : (
        <Check className="size-3.5" strokeWidth={2.75} aria-hidden="true" />
      );
    case "running":
      return <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />;
    case "blocked":
      return <ShieldAlert className="size-3.5" aria-hidden="true" />;
    case "halted":
      return <CircleSlash className="size-3.5" aria-hidden="true" />;
    case "pending":
    default:
      return <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />;
  }
}

const STATUS_TEXT: Record<DisplayStatus, string> = {
  pending: "Waiting",
  running: "In progress",
  completed: "Passed",
  blocked: "Blocked",
  halted: "Stopped before finishing",
};

export function StageStepper({
  stages,
  isStreaming,
}: StageStepperProps): React.ReactElement {
  const completedCount = stages.filter((s) => s.status === "completed").length;
  const isHalted = !isStreaming && stages.some((s) => s.status === "running");
  const focusStage =
    stages.find((s) => s.status === "running") ??
    stages.find((s) => s.status === "blocked") ??
    [...stages].reverse().find((s) => s.detail) ??
    null;
  const activeDetail = focusStage?.detail;
  const isBlocked = stages.some((s) => s.status === "blocked");
  const isSealed = stages.some(
    (s) => s.stage === AUDIT_STAGE_ID && s.status === "completed",
  );

  return (
    <section
      className="rounded-xl border border-line/80 bg-surface-sunken/70 px-4 pt-3.5 pb-3 sm:px-5"
      aria-label="LangGraph execution pipeline progress"
    >
      <div className="mb-3 flex items-center justify-between gap-3 text-xs">
        <span className="font-medium text-ink-2">Governed pipeline</span>
        <span
          className={cn(
            "font-medium tabular",
            isBlocked
              ? "text-danger-ink"
              : isSealed
                ? "text-brass-ink"
                : isHalted
                  ? "text-warning-ink"
                  : "text-ink-3",
          )}
        >
          {isBlocked
            ? "Stopped by governance"
            : isSealed
              ? "Sealed in audit ledger"
              : isHalted
                ? `Stopped after ${completedCount} of ${stages.length} checkpoints`
                : `${completedCount} of ${stages.length} checkpoints passed`}
        </span>
      </div>

      <ol className="grid" style={{ gridTemplateColumns: `repeat(${stages.length}, minmax(0, 1fr))` }}>
        {stages.map((item, idx) => {
          const isSeal = item.stage === AUDIT_STAGE_ID;
          const status = toDisplayStatus(item.status, isStreaming);
          const next = stages[idx + 1];
          const connectorDone =
            item.status === "completed" &&
            next !== undefined &&
            next.status !== "pending";
          const connectorPartial =
            item.status === "completed" && next?.status === "pending";
          const tooltip = [
            `${item.label}: ${STATUS_TEXT[status]}`,
            item.detail ?? STAGE_GUIDE[item.stage],
          ]
            .filter(Boolean)
            .join("\n");

          return (
            <li
              key={item.stage}
              title={tooltip}
              className="relative flex flex-col items-center"
            >
              {idx < stages.length - 1 && (
                <span
                  className="absolute top-[13px] left-[calc(50%+16px)] right-[calc(-50%+16px)] h-[2px] overflow-hidden rounded-full bg-line-strong/70"
                  aria-hidden="true"
                >
                  <span
                    className={cn(
                      "block h-full rounded-full bg-gradient-to-r from-verdigris to-[#22b3a6] transition-[width] duration-500 ease-out",
                      connectorDone ? "w-full" : connectorPartial ? "w-1/3" : "w-0",
                    )}
                  />
                </span>
              )}
              <span
                className={cn(
                  "relative z-[1] inline-flex size-7 items-center justify-center rounded-full border-[1.5px] transition-[background-color,border-color,color,box-shadow] duration-300",
                  nodeClasses(status, isSeal),
                )}
              >
                <NodeIcon status={status} isSeal={isSeal} />
              </span>
              <span
                className={cn(
                  "mt-2 hidden max-w-full truncate px-0.5 text-center text-[0.6875rem] leading-tight sm:block",
                  status === "pending" && "text-ink-4",
                  status === "running" && "font-semibold text-verdigris-ink",
                  status === "completed" &&
                    (isSeal ? "font-medium text-brass-ink" : "text-ink-2"),
                  status === "blocked" && "font-semibold text-danger-ink",
                  status === "halted" && "font-semibold text-warning-ink",
                )}
              >
                {item.shortLabel}
              </span>
              <span className="sr-only">
                {item.label}: {STATUS_TEXT[status]}
              </span>
            </li>
          );
        })}
      </ol>

      {(activeDetail || focusStage) && (
        <p
          className="mt-3 flex min-w-0 items-baseline gap-1.5 border-t border-line/70 pt-2.5 text-xs leading-relaxed text-ink-3"
          aria-live="polite"
        >
          {focusStage && (
            <span className="shrink-0 font-medium text-ink-2">
              {focusStage.label}
              {activeDetail ? ":" : ""}
            </span>
          )}
          {activeDetail && <span className="min-w-0">{activeDetail}</span>}
        </p>
      )}
    </section>
  );
}
