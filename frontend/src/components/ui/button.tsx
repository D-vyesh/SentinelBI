/**
 * Purpose:
 *   Composable `Button` UI primitive supporting `asChild` Radix slot forwarding and CVA variants.
 *
 * Variants:
 *   - `default`: glossy verdigris primary action (one per view).
 *   - `secondary`: quiet filled action on white panels.
 *   - `outline`: bordered action for toolbars.
 *   - `ghost`: icon and inline actions.
 *   - `danger`: destructive / stop actions.
 */
import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "relative inline-flex select-none items-center justify-center gap-2 whitespace-nowrap font-medium transition-[background-color,border-color,color,box-shadow,transform] duration-150 ease-out focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-verdigris active:translate-y-px disabled:pointer-events-none disabled:opacity-45 [&_svg]:pointer-events-none [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default:
          "bg-gradient-to-b from-[#12918a] to-verdigris text-white shadow-gloss hover:from-[#0f857e] hover:to-verdigris-hover",
        secondary:
          "bg-surface-sunken text-ink ring-1 ring-line ring-inset hover:bg-surface-hover",
        outline:
          "border border-line-strong/80 bg-surface text-ink-2 shadow-hairline hover:border-line-strong hover:bg-surface-sunken hover:text-ink",
        ghost: "text-ink-2 hover:bg-surface-hover hover:text-ink",
        danger:
          "border border-danger/30 bg-danger-soft text-danger-ink hover:border-danger/50 hover:bg-[#fbdde3]",
      },
      size: {
        default: "h-10 rounded-[0.7rem] px-4 text-sm [&_svg]:size-4",
        sm: "h-8 rounded-lg px-3 text-[0.8125rem] [&_svg]:size-3.5",
        lg: "h-11 rounded-xl px-5 text-[0.9375rem] [&_svg]:size-4",
        icon: "size-9 rounded-lg [&_svg]:size-4",
        "icon-sm": "size-8 rounded-lg [&_svg]:size-3.5",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "button";
    return (
      <Comp
        ref={ref}
        className={cn(buttonVariants({ variant, size, className }))}
        {...props}
      />
    );
  },
);
Button.displayName = "Button";
