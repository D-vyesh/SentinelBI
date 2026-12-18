/**
 * Purpose:
 *   Always-visible governance context: the active persona's row-level-security
 *   region scope, PII clearance, and live API health.
 */
import { Eye, EyeOff, Globe2 } from "lucide-react";

import { useApiHealth } from "@/hooks/useCockpitQueries";
import { cn } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";
import { getPersonaDefinition } from "@/types/personas";

export function ScopeChips({
  className,
}: {
  className?: string;
}): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const persona = getPersonaDefinition(activePersona);

  return (
    <div
      className={cn("flex min-w-0 items-center gap-1.5", className)}
      aria-label="Active governance scope"
    >
      <span
        className="inline-flex h-7 min-w-0 items-center gap-1.5 rounded-full border border-line/90 bg-surface/80 px-2.5 text-xs text-ink-2"
        title="Row-level security: regions this persona can query"
      >
        <Globe2 className="size-3.5 shrink-0 text-verdigris" aria-hidden="true" />
        <span className="shrink-0 text-ink-3">RLS</span>
        <span className="truncate font-medium text-ink">
          {persona.allowedRegions}
        </span>
      </span>
      <span
        className={cn(
          "inline-flex h-7 shrink-0 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium ring-1 ring-inset",
          persona.piiCleared
            ? "bg-info-soft text-info-ink ring-info/20"
            : "bg-warning-soft text-warning-ink ring-warning/25",
        )}
        title={
          persona.piiCleared
            ? "Personally identifiable fields are visible to this persona"
            : "Personally identifiable fields are masked for this persona"
        }
      >
        {persona.piiCleared ? (
          <Eye className="size-3.5" aria-hidden="true" />
        ) : (
          <EyeOff className="size-3.5" aria-hidden="true" />
        )}
        {persona.piiCleared ? "PII visible" : "PII masked"}
      </span>
    </div>
  );
}

export function ApiStatus({
  className,
  tone = "light",
  showEnvironment = false,
}: {
  className?: string;
  tone?: "light" | "dark";
  showEnvironment?: boolean;
}): React.ReactElement {
  const healthQuery = useApiHealth();
  const isHealthy = healthQuery.data?.status === "ok";
  const state = healthQuery.isPending
    ? "checking"
    : isHealthy
      ? "online"
      : "offline";

  const label =
    state === "checking"
      ? "Checking API"
      : state === "online"
        ? "API online"
        : "API offline";

  return (
    <span
      className={cn(
        "inline-flex items-center gap-2 text-xs font-medium",
        tone === "dark" ? "text-white/75" : "text-ink-2",
        className,
      )}
      role="status"
      aria-live="polite"
    >
      <span className="relative flex size-2.5 items-center justify-center">
        {state === "online" && (
          <span className="absolute inline-flex size-full animate-ping rounded-full bg-[#2bc4a8] opacity-40 motion-reduce:hidden" />
        )}
        <span
          className={cn(
            "relative inline-flex size-2 rounded-full",
            state === "online" && "bg-[#22b39a]",
            state === "offline" && "bg-danger",
            state === "checking" && "bg-ink-4",
          )}
        />
      </span>
      <span>{label}</span>
      {state === "online" &&
        healthQuery.data?.llm_failover_active &&
        healthQuery.data?.llm_provider && (
          <span
            className={cn(
              "rounded-md px-1.5 py-px text-[0.6875rem] font-medium",
              tone === "dark"
                ? "bg-amber-400/20 text-amber-200"
                : "bg-warning-soft text-warning-ink",
            )}
            title={`Automatic LLM failover active — serving via ${healthQuery.data.llm_provider}`}
          >
            Failover: {healthQuery.data.llm_provider}
          </span>
        )}
      {showEnvironment && healthQuery.data?.environment && (
        <span
          className={cn(
            "rounded-md px-1.5 py-px text-[0.6875rem] capitalize",
            tone === "dark" ? "bg-white/8 text-white/60" : "bg-surface-sunken text-ink-3",
          )}
        >
          {healthQuery.data.environment}
        </span>
      )}
    </span>
  );
}
