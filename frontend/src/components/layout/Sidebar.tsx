/**
 * Purpose:
 *   Desktop navigation rail (≥ lg): brand, cockpit destinations with live anomaly
 *   count, and API health footer.
 */
import { ApiStatus } from "@/components/layout/GovernanceScope";
import { BrandMark } from "@/components/layout/BrandMark";
import { NAV_ITEMS } from "@/components/layout/navigation";
import { useAnomalies } from "@/hooks/useCockpitQueries";
import { cn } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";

export function Sidebar(): React.ReactElement {
  const activeTab = useCockpitStore((s) => s.activeTab);
  const setActiveTab = useCockpitStore((s) => s.setActiveTab);
  const activePersona = useCockpitStore((s) => s.activePersona);
  const anomaliesQuery = useAnomalies(activePersona);
  const anomalyCount = anomaliesQuery.data?.items.length;

  return (
    <aside
      className="fixed inset-y-0 left-0 z-40 hidden w-[var(--sidebar-width)] flex-col overflow-hidden bg-rail text-white lg:flex"
      aria-label="Primary"
    >
      {/* Ambient light on the rail */}
      <div
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(28rem_20rem_at_0%_0%,rgb(35_179_166/0.18),transparent_70%),linear-gradient(180deg,transparent_55%,rgb(14_42_58/0.9))]"
        aria-hidden="true"
      />

      <div className="relative flex h-full flex-col px-4 pt-6 pb-5">
        <div className="px-2">
          <BrandMark withWordmark tone="light" />
          <p className="mt-2 text-xs leading-snug text-white/50">
            Governed retail analytics
          </p>
        </div>

        <nav aria-label="Cockpit workspace views" className="mt-9">
          <ul className="space-y-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const isActive = activeTab === item.id;
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => setActiveTab(item.id)}
                    aria-current={isActive ? "page" : undefined}
                    className={cn(
                      "group relative flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-[0.875rem] font-medium transition-[background-color,color] duration-150 focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-[#5fd3c3]",
                      isActive
                        ? "bg-white/[0.09] text-white shadow-[inset_0_1px_0_rgb(255_255_255/0.06)]"
                        : "text-white/62 hover:bg-white/[0.05] hover:text-white",
                    )}
                  >
                    {isActive && (
                      <span
                        className="absolute top-2 bottom-2 -left-4 w-[3px] rounded-r-full bg-[#3fd0bd] shadow-[0_0_12px_rgb(63_208_189/0.7)]"
                        aria-hidden="true"
                      />
                    )}
                    <Icon
                      className={cn(
                        "size-[1.125rem] shrink-0 transition-colors",
                        isActive
                          ? "text-[#5fd3c3]"
                          : "text-white/45 group-hover:text-white/75",
                      )}
                      aria-hidden="true"
                    />
                    <span className="min-w-0 flex-1 truncate">{item.label}</span>
                    {item.id === "anomalies" &&
                      anomalyCount !== undefined &&
                      anomalyCount > 0 && (
                        <span className="rounded-full bg-[#f0a33a]/18 px-2 text-[0.6875rem] leading-5 font-semibold text-[#f6c27a] tabular">
                          {anomalyCount}
                          <span className="sr-only"> active anomalies</span>
                        </span>
                      )}
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>

        <div className="mt-auto space-y-3 border-t border-white/8 px-2 pt-4">
          <ApiStatus tone="dark" showEnvironment />
          <p className="text-[0.6875rem] leading-relaxed text-white/38">
            Every query runs under row-level security and is sealed in the
            audit ledger.
          </p>
        </div>
      </div>
    </aside>
  );
}
