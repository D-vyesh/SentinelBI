/**
 * Purpose:
 *   Accessible status and metadata `Badge` UI primitive styled with CVA variants.
 *
 * Notes:
 *   - Status variants (`success`, `warning`, `destructive`, `info`) are reserved for
 *     state and should always carry a text label or icon, never color alone.
 *   - `seal` (brass) marks cryptographically sealed / certified artefacts.
 */
import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex max-w-full items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[0.75rem] font-medium leading-5 ring-1 ring-inset transition-colors [&_svg]:size-3 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default: "bg-verdigris text-white ring-transparent",
        secondary: "bg-surface-sunken text-ink-2 ring-line",
        outline: "bg-surface text-ink-2 ring-line-strong/70",
        success: "bg-verdigris-soft text-verdigris-ink ring-verdigris/20",
        warning: "bg-warning-soft text-warning-ink ring-warning/25",
        destructive: "bg-danger-soft text-danger-ink ring-danger/20",
        info: "bg-info-soft text-info-ink ring-info/20",
        seal: "bg-brass-soft text-brass-ink ring-brass/25",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);

export type BadgeVariant = NonNullable<
  VariantProps<typeof badgeVariants>["variant"]
>;

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {
  /** Render a small leading status dot in the current text color. */
  dot?: boolean;
}

export function Badge({
  className,
  variant,
  dot = false,
  children,
  ...props
}: BadgeProps): React.ReactElement {
  return (
    <span className={cn(badgeVariants({ variant }), className)} {...props}>
      {dot && (
        <span
          className="size-1.5 shrink-0 rounded-full bg-current"
          aria-hidden="true"
        />
      )}
      {children}
    </span>
  );
}
