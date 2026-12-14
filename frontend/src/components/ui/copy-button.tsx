/**
 * Purpose:
 *   Clipboard copy button with transient "Copied" confirmation and a polite
 *   live-region announcement.
 */
import { useEffect, useRef, useState } from "react";
import { Check, Copy } from "lucide-react";

import { Button, type ButtonProps } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface CopyButtonProps extends Omit<ButtonProps, "onClick" | "children"> {
  value: string;
  /** Accessible name, e.g. "Copy audit entry ID". */
  label: string;
  /** Show the "Copy" / "Copied" text next to the icon. */
  showText?: boolean;
}

export function CopyButton({
  value,
  label,
  showText = false,
  variant = "ghost",
  size = showText ? "sm" : "icon-sm",
  className,
  ...props
}: CopyButtonProps): React.ReactElement {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, []);

  async function handleCopy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard API unavailable (non-secure context).
    }
  }

  return (
    <Button
      type="button"
      variant={variant}
      size={size}
      onClick={() => void handleCopy()}
      aria-label={label}
      title={label}
      className={cn(className)}
      {...props}
    >
      {copied ? (
        <Check className="text-verdigris" aria-hidden="true" />
      ) : (
        <Copy aria-hidden="true" />
      )}
      {showText && <span>{copied ? "Copied" : "Copy"}</span>}
      <span className="sr-only" aria-live="polite">
        {copied ? "Copied to clipboard" : ""}
      </span>
    </Button>
  );
}
