/**
 * Purpose:
 *   Demo persona switcher. Shows who the cockpit is acting as and what that persona
 *   can see (RLS regions, PII clearance, audit access) before switching.
 *
 * Behavior:
 *   - Switching calls `setActivePersona`, which also starts a fresh conversation
 *     thread in the cockpit store.
 */
import { ChevronsUpDown, Eye, EyeOff, FileLock2, Globe2 } from "lucide-react";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";
import {
  PERSONAS,
  getPersonaDefinition,
  type PersonaDefinition,
  type PersonaId,
} from "@/types/personas";

const AVATAR_TONES: Record<PersonaId, string> = {
  Global_VP: "from-[#1fa89c] to-[#0a6c66]",
  APAC_Manager: "from-[#5b7cf0] to-[#2c48b5]",
  EMEA_Analyst: "from-[#c46aa8] to-[#8a3a78]",
  Auditor_RO: "from-[#c99545] to-[#8c5f1f]",
};

export function PersonaAvatar({
  persona,
  size = "md",
  className,
}: {
  persona: PersonaDefinition;
  size?: "sm" | "md";
  className?: string;
}): React.ReactElement {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-full bg-gradient-to-br font-semibold text-white shadow-[inset_0_1px_0_rgb(255_255_255/0.3),0_1px_2px_rgb(15_30_46/0.2)]",
        size === "sm" ? "size-6 text-[0.625rem]" : "size-8 text-[0.6875rem]",
        AVATAR_TONES[persona.id],
        className,
      )}
    >
      {persona.initials}
    </span>
  );
}

function AccessFacts({
  persona,
}: {
  persona: PersonaDefinition;
}): React.ReactElement {
  return (
    <span className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-ink-3">
      <span className="inline-flex items-center gap-1">
        <Globe2 className="size-3" aria-hidden="true" />
        {persona.allowedRegions}
      </span>
      <span className="inline-flex items-center gap-1">
        {persona.piiCleared ? (
          <Eye className="size-3" aria-hidden="true" />
        ) : (
          <EyeOff className="size-3" aria-hidden="true" />
        )}
        {persona.piiCleared ? "PII visible" : "PII masked"}
      </span>
      {persona.canViewAuditLedger && (
        <span className="inline-flex items-center gap-1">
          <FileLock2 className="size-3" aria-hidden="true" />
          Audit access
        </span>
      )}
    </span>
  );
}

interface PersonaSwitcherProps {
  variant?: "full" | "compact";
  className?: string;
}

export function PersonaSwitcher({
  variant = "full",
  className,
}: PersonaSwitcherProps): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const setActivePersona = useCockpitStore((s) => s.setActivePersona);
  const active = getPersonaDefinition(activePersona);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        aria-label={`Demo persona switcher. Acting as ${active.displayName}`}
        className={cn(
          "group inline-flex items-center gap-2.5 rounded-xl border border-line/90 bg-surface/80 text-left shadow-hairline transition-[border-color,background-color,box-shadow] duration-150 hover:border-line-strong hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-verdigris data-[state=open]:border-verdigris/40 data-[state=open]:bg-surface",
          variant === "full" ? "h-11 py-1.5 pr-2.5 pl-1.5" : "h-10 py-1 pr-2 pl-1",
          className,
        )}
      >
        <PersonaAvatar persona={active} />
        {variant === "full" && (
          <span className="min-w-0 leading-tight">
            <span className="block truncate text-[0.8125rem] font-semibold text-ink">
              {active.displayName}
            </span>
            <span className="block truncate text-[0.6875rem] text-ink-3">
              {active.roleLabel}
            </span>
          </span>
        )}
        <ChevronsUpDown
          className="size-3.5 shrink-0 text-ink-4 transition-colors group-hover:text-ink-3"
          aria-hidden="true"
        />
      </DropdownMenuTrigger>

      <DropdownMenuContent align="end" className="w-[min(22rem,calc(100vw-1.5rem))]">
        <DropdownMenuLabel className="space-y-0.5">
          <span className="block text-[0.8125rem] font-semibold text-ink">
            Act as
          </span>
          <span className="block font-normal leading-snug">
            Each persona sees different regions and fields. Switching starts a
            new conversation.
          </span>
        </DropdownMenuLabel>
        <DropdownMenuRadioGroup
          value={activePersona}
          onValueChange={(value) => setActivePersona(value as PersonaId)}
          className="mt-1 space-y-0.5"
        >
          {PERSONAS.map((persona) => (
            <DropdownMenuRadioItem key={persona.id} value={persona.id}>
              <PersonaAvatar persona={persona} className="mt-0.5" />
              <span className="min-w-0">
                <span className="block text-[0.8125rem] font-semibold text-ink">
                  {persona.displayName}
                </span>
                <span className="block text-xs text-ink-3">
                  {persona.roleLabel}
                  <span className="text-ink-4"> · </span>
                  <span className="font-mono text-[0.6875rem]">{persona.id}</span>
                </span>
                <AccessFacts persona={persona} />
              </span>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
