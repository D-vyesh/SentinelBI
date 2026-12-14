/**
 * Purpose:
 *   Shared mapping from backend severity / status codes to badge variants, accent
 *   colors, and sentence-case display labels so every view renders them alike.
 */
import type { BadgeVariant } from "@/components/ui/badge";

export function toSentenceCase(raw: string): string {
  const lower = raw.replace(/_/g, " ").toLowerCase();
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

export function severityBadgeVariant(severity: string): BadgeVariant {
  switch (severity.toUpperCase()) {
    case "CRITICAL":
    case "ERROR":
      return "destructive";
    case "HIGH":
    case "WARNING":
      return "warning";
    case "MEDIUM":
    case "INFO":
      return "info";
    default:
      return "outline";
  }
}

/** Solid accent color for markers, rails, and dots (never used for text). */
export function severityAccent(severity: string): string {
  switch (severity.toUpperCase()) {
    case "CRITICAL":
    case "ERROR":
      return "var(--danger)";
    case "HIGH":
    case "WARNING":
      return "var(--warning)";
    case "MEDIUM":
    case "INFO":
      return "var(--info)";
    default:
      return "var(--ink-4)";
  }
}

export function ledgerStatusVariant(status: string): BadgeVariant {
  switch (status.toUpperCase()) {
    case "ALLOWED":
      return "success";
    case "BLOCKED":
      return "destructive";
    case "CACHED":
      return "info";
    case "ERROR":
      return "warning";
    default:
      return "outline";
  }
}
