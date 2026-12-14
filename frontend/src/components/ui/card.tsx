/**
 * Purpose:
 *   Composable `Card` panel primitives (`Card`, `CardHeader`, `CardTitle`,
 *   `CardDescription`, `CardContent`, `CardFooter`).
 *
 * Hierarchy:
 *   - `Card` is the primary white panel (large radius, layered navy-tinted shadow).
 *   - `Inset` is a sunken secondary surface used inside panels (smaller radius, no shadow).
 */
import * as React from "react";

import { cn } from "@/lib/utils";

export function Card({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>): React.ReactElement {
  return (
    <div
      className={cn(
        "rounded-panel border border-line/90 bg-surface text-ink shadow-panel",
        className,
      )}
      {...props}
    />
  );
}

export function CardHeader({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>): React.ReactElement {
  return (
    <div
      className={cn("flex flex-col gap-1 p-5 sm:px-6 sm:pt-6", className)}
      {...props}
    />
  );
}

export function CardTitle({
  className,
  ...props
}: React.HTMLAttributes<HTMLHeadingElement>): React.ReactElement {
  return (
    <h3
      className={cn(
        "text-[0.9875rem] font-semibold leading-snug tracking-[-0.01em] text-ink",
        className,
      )}
      {...props}
    />
  );
}

export function CardDescription({
  className,
  ...props
}: React.HTMLAttributes<HTMLParagraphElement>): React.ReactElement {
  return (
    <p
      className={cn("text-[0.8125rem] leading-relaxed text-ink-3", className)}
      {...props}
    />
  );
}

export function CardContent({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>): React.ReactElement {
  return (
    <div className={cn("px-5 pb-5 sm:px-6 sm:pb-6", className)} {...props} />
  );
}

export function CardFooter({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>): React.ReactElement {
  return (
    <div
      className={cn(
        "flex items-center gap-3 border-t border-line px-5 py-3.5 sm:px-6",
        className,
      )}
      {...props}
    />
  );
}

export function Inset({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>): React.ReactElement {
  return (
    <div
      className={cn(
        "rounded-xl border border-line/80 bg-surface-sunken",
        className,
      )}
      {...props}
    />
  );
}
