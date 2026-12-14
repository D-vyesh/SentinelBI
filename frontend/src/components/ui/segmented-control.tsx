/**
 * Purpose:
 *   Segmented toggle group for mutually exclusive filters and view modes.
 *   Each segment is a `button` with `aria-pressed`, grouped under an accessible label.
 */
import type { LucideIcon } from "lucide-react";

import { cn } from "@/lib/utils";

export interface SegmentedOption<T extends string> {
  value: T;
  label: string;
  icon?: LucideIcon;
  count?: number;
  /** Small status dot rendered before the label (any CSS color). */
  dotColor?: string;
}

interface SegmentedControlProps<T extends string> {
  value: T;
  onChange: (value: T) => void;
  options: ReadonlyArray<SegmentedOption<T>>;
  ariaLabel: string;
  size?: "sm" | "md";
  className?: string;
  /** Hide labels below the `sm` breakpoint when an icon is present. */
  compactOnMobile?: boolean;
}

export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
  ariaLabel,
  size = "md",
  className,
  compactOnMobile = false,
}: SegmentedControlProps<T>): React.ReactElement {
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className={cn(
        "scrollbar-none inline-flex max-w-full items-center gap-0.5 overflow-x-auto rounded-xl bg-surface-sunken p-1 ring-1 ring-line ring-inset",
        className,
      )}
    >
      {options.map((opt) => {
        const active = opt.value === value;
        const Icon = opt.icon;
        return (
          <button
            key={opt.value}
            type="button"
            aria-pressed={active}
            title={compactOnMobile ? opt.label : undefined}
            onClick={() => onChange(opt.value)}
            className={cn(
              "inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg font-medium transition-[color,background-color,box-shadow] duration-150 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-verdigris",
              size === "sm" ? "h-7 px-2.5 text-xs" : "h-8 px-3 text-[0.8125rem]",
              active
                ? "bg-surface text-ink shadow-[0_1px_2px_rgb(15_30_46/0.08),0_0_0_1px_rgb(15_30_46/0.06)]"
                : "text-ink-3 hover:text-ink",
            )}
          >
            {opt.dotColor && (
              <span
                className="size-1.5 rounded-full"
                style={{ backgroundColor: opt.dotColor }}
                aria-hidden="true"
              />
            )}
            {Icon && <Icon className="size-3.5 shrink-0" aria-hidden="true" />}
            <span className={cn(compactOnMobile && Icon && "sr-only sm:not-sr-only")}>
              {opt.label}
            </span>
            {opt.count !== undefined && (
              <span
                className={cn(
                  "rounded-full px-1.5 text-[0.6875rem] leading-4 tabular",
                  active ? "bg-surface-sunken text-ink-2" : "bg-line/70 text-ink-3",
                )}
              >
                {opt.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
