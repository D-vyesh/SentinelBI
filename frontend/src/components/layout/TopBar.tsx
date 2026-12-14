/**
 * Purpose:
 *   Sticky frosted top bar carrying the persistent governance context (RLS scope,
 *   PII clearance, API health) and the persona switcher. On < lg it also carries
 *   the brand and current view name.
 */
import { BrandMark } from "@/components/layout/BrandMark";
import { ApiStatus, ScopeChips } from "@/components/layout/GovernanceScope";
import { NAV_ITEM_BY_ID } from "@/components/layout/navigation";
import { PersonaSwitcher } from "@/components/layout/PersonaSwitcher";
import { useCockpitStore } from "@/stores/cockpitStore";

export function TopBar(): React.ReactElement {
  const activeTab = useCockpitStore((s) => s.activeTab);
  const current = NAV_ITEM_BY_ID[activeTab];

  return (
    <header className="glass sticky top-0 z-30 border-b border-line/70 shadow-[0_1px_0_rgb(255_255_255/0.6)]">
      {/* < lg: brand row */}
      <div className="flex h-14 items-center justify-between gap-3 px-4 sm:px-6 lg:hidden">
        <div className="flex min-w-0 items-center gap-2.5">
          <BrandMark />
          <div className="min-w-0 leading-tight">
            <p className="font-display text-[0.9375rem] font-semibold text-ink">
              SentinelBI
            </p>
            <p className="truncate text-xs text-ink-3">{current.label}</p>
          </div>
        </div>
        <PersonaSwitcher variant="compact" className="sm:hidden" />
        <PersonaSwitcher className="hidden sm:inline-flex" />
      </div>

      {/* Governance context row */}
      <div className="flex h-11 items-center justify-between gap-3 border-t border-line/60 px-4 sm:px-6 lg:h-16 lg:border-t-0 lg:px-8">
        <ScopeChips className="scrollbar-none overflow-x-auto" />
        <div className="flex shrink-0 items-center gap-4">
          <ApiStatus className="hidden sm:inline-flex" />
          <span className="hidden h-6 w-px bg-line lg:block" aria-hidden="true" />
          <PersonaSwitcher className="hidden lg:inline-flex" />
        </div>
      </div>
    </header>
  );
}
