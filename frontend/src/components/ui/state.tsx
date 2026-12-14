/**
 * Purpose:
 *   Shared loading, empty, and error state primitives so every view communicates
 *   waiting, emptiness, and failure the same way.
 */
import { AlertOctagon, RefreshCw, type LucideIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export function Skeleton({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>): React.ReactElement {
  return (
    <div
      aria-hidden="true"
      className={cn("skeleton rounded-xl", className)}
      {...props}
    />
  );
}

interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  description?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
  tone?: "neutral" | "verdigris";
  size?: "sm" | "md";
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className,
  tone = "neutral",
  size = "md",
}: EmptyStateProps): React.ReactElement {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center rounded-panel border border-dashed border-line-strong/80 bg-surface/60 text-center",
        size === "md" ? "gap-3 px-6 py-12" : "gap-2 px-4 py-7",
        className,
      )}
    >
      <span
        className={cn(
          "inline-flex items-center justify-center rounded-2xl ring-1",
          size === "md" ? "size-12" : "size-10",
          tone === "verdigris"
            ? "bg-verdigris-soft text-verdigris ring-verdigris/15"
            : "bg-surface-sunken text-ink-3 ring-line",
        )}
      >
        <Icon className={size === "md" ? "size-5" : "size-4"} aria-hidden="true" />
      </span>
      <div className="space-y-1">
        <p
          className={cn(
            "font-semibold text-ink",
            size === "md" ? "text-[0.9375rem]" : "text-sm",
          )}
        >
          {title}
        </p>
        {description && (
          <p className="mx-auto max-w-md text-[0.8125rem] leading-relaxed text-ink-3">
            {description}
          </p>
        )}
      </div>
      {action && <div className="pt-1">{action}</div>}
    </div>
  );
}

interface ErrorStateProps {
  title: string;
  message?: string;
  onRetry?: () => void;
  isRetrying?: boolean;
  className?: string;
}

export function ErrorState({
  title,
  message,
  onRetry,
  isRetrying = false,
  className,
}: ErrorStateProps): React.ReactElement {
  return (
    <div
      role="alert"
      className={cn(
        "flex flex-col gap-3 rounded-xl border border-danger/20 bg-danger-soft/70 p-4 sm:flex-row sm:items-center sm:justify-between",
        className,
      )}
    >
      <div className="flex items-start gap-3">
        <AlertOctagon
          className="mt-0.5 size-4 shrink-0 text-danger"
          aria-hidden="true"
        />
        <div className="space-y-0.5">
          <p className="text-sm font-semibold text-danger-ink">{title}</p>
          {message && (
            <p className="text-[0.8125rem] break-words text-danger-ink/85">
              {message}
            </p>
          )}
        </div>
      </div>
      {onRetry && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onRetry}
          disabled={isRetrying}
          className="self-start sm:self-auto"
        >
          <RefreshCw
            className={cn(isRetrying && "animate-spin")}
            aria-hidden="true"
          />
          Try again
        </Button>
      )}
    </div>
  );
}
