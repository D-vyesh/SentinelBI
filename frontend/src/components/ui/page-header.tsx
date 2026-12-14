/**
 * Purpose:
 *   Consistent page-level header for each cockpit view: display title, one-line
 *   description, optional supporting meta, and right-aligned actions that wrap
 *   below the title on narrow screens.
 */
import type { LucideIcon } from "lucide-react";

import { cn } from "@/lib/utils";

interface PageHeaderProps {
  title: string;
  description?: React.ReactNode;
  icon?: LucideIcon;
  actions?: React.ReactNode;
  className?: string;
}

export function PageHeader({
  title,
  description,
  icon: Icon,
  actions,
  className,
}: PageHeaderProps): React.ReactElement {
  return (
    <header
      className={cn(
        "flex flex-col gap-4 md:flex-row md:items-end md:justify-between",
        className,
      )}
    >
      <div className="min-w-0 space-y-1.5">
        <div className="flex items-center gap-3">
          {Icon && (
            <span className="hidden size-10 shrink-0 items-center justify-center rounded-xl bg-surface text-verdigris shadow-panel ring-1 ring-line sm:inline-flex">
              <Icon className="size-[1.125rem]" aria-hidden="true" />
            </span>
          )}
          <h1 className="font-display text-[1.625rem] font-semibold leading-tight text-ink sm:text-[1.875rem]">
            {title}
          </h1>
        </div>
        {description && (
          <p className="max-w-[68ch] text-[0.875rem] leading-relaxed text-ink-3">
            {description}
          </p>
        )}
      </div>
      {actions && (
        <div className="flex flex-wrap items-center gap-2 md:shrink-0 md:justify-end">
          {actions}
        </div>
      )}
    </header>
  );
}
