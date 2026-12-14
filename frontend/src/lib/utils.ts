/**
 * Purpose:
 *   Provides the `cn` class-name merging utility combining `clsx` and `tailwind-merge`.
 */
import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
