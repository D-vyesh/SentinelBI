/**
 * Purpose:
 *   Provides the `cn` class-name merging utility combining `clsx` and `tailwind-merge`.
 */
import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

/** Formats a backend region list such as `APAC,EMEA` as readable text: `APAC, EMEA`. */
export function formatRegionList(regions: string): string {
  return regions
    .split(",")
    .map((r) => r.trim())
    .filter(Boolean)
    .join(", ");
}
