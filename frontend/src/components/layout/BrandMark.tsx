/**
 * Purpose:
 *   SentinelBI brand mark (shield with a watch lens) and wordmark.
 */
import { useId } from "react";

import { cn } from "@/lib/utils";

interface BrandMarkProps {
  className?: string;
  /** Render the wordmark next to the mark. */
  withWordmark?: boolean;
  /** Wordmark color scheme. */
  tone?: "light" | "dark";
}

export function BrandMark({
  className,
  withWordmark = false,
  tone = "dark",
}: BrandMarkProps): React.ReactElement {
  const gradientId = `brand-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <svg
        viewBox="0 0 32 32"
        className="size-8 shrink-0 drop-shadow-[0_4px_10px_rgb(11_122_114/0.35)]"
        aria-hidden="true"
      >
        <defs>
          <linearGradient id={gradientId} x1="6" y1="3" x2="26" y2="29">
            <stop offset="0" stopColor="#23b3a6" />
            <stop offset="1" stopColor="#0a6c66" />
          </linearGradient>
        </defs>
        <path
          d="M16 2.5 27 6.6v8.1c0 7-4.6 12.1-11 14.8C9.6 26.8 5 21.7 5 14.7V6.6Z"
          fill={`url(#${gradientId})`}
        />
        <path
          d="M16 2.5 27 6.6v8.1c0 7-4.6 12.1-11 14.8C9.6 26.8 5 21.7 5 14.7V6.6Z"
          fill="none"
          stroke="white"
          strokeOpacity="0.28"
        />
        <path
          d="M9.2 15.4c1.9-3 4.2-4.5 6.8-4.5s4.9 1.5 6.8 4.5c-1.9 3-4.2 4.5-6.8 4.5s-4.9-1.5-6.8-4.5Z"
          fill="none"
          stroke="white"
          strokeWidth="1.7"
          strokeLinejoin="round"
        />
        <circle cx="16" cy="15.4" r="2.3" fill="white" />
      </svg>
      {withWordmark && (
        <span
          className={cn(
            "font-display text-[1.0625rem] font-semibold leading-none",
            tone === "light" ? "text-white" : "text-ink",
          )}
        >
          SentinelBI
        </span>
      )}
    </span>
  );
}
