/**
 * Purpose:
 *   Bottom tab bar for phones and tablets (< lg), with safe-area padding and a
 *   live anomaly count on the Anomalies tab.
 */
import { NAV_ITEMS } from "@/components/layout/navigation";
import { useAnomalies } from "@/hooks/useCockpitQueries";
import { cn } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";

export function MobileNav(): React.ReactElement {
  const activeTab = useCockpitStore((s) => s.activeTab);
  const setActiveTab = useCockpitStore((s) => s.setActiveTab);
  const activePersona = useCockpitStore((s) => s.activePersona);
  const anomaliesQuery = useAnomalies(activePersona);
  const anomalyCount = anomaliesQuery.data?.items.length ?? 0;

  return (
    <nav
      aria-label="Cockpit workspace views"
      className="glass fixed inset-x-0 bottom-0 z-40 border-t border-line/80 pb-[env(safe-area-inset-bottom)] shadow-[0_-8px_24px_-16px_rgb(15_30_46/0.25)] lg:hidden"
    >
      <ul className="mx-auto grid h-16 max-w-xl grid-cols-4 px-2">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = activeTab === item.id;
          return (
            <li key={item.id} className="flex">
              <button
                type="button"
                onClick={() => setActiveTab(item.id)}
                aria-current={isActive ? "page" : undefined}
                className={cn(
                  "relative flex flex-1 flex-col items-center justify-center gap-1 rounded-xl text-[0.6875rem] font-medium transition-colors focus-visible:outline-2 focus-visible:-outline-offset-4 focus-visible:outline-verdigris",
                  isActive ? "text-verdigris-ink" : "text-ink-3 hover:text-ink",
                )}
              >
                <span
                  className={cn(
                    "relative inline-flex h-7 w-12 items-center justify-center rounded-full transition-colors duration-200",
                    isActive && "bg-verdigris-soft",
                  )}
                >
                  <Icon className="size-[1.125rem]" aria-hidden="true" />
                  {item.id === "anomalies" && anomalyCount > 0 && (
                    <span
                      className="absolute -top-0.5 right-1.5 min-w-4 rounded-full bg-warning px-1 text-center text-[0.625rem] leading-4 font-semibold text-white ring-2 ring-white tabular"
                      aria-hidden="true"
                    >
                      {anomalyCount}
                    </span>
                  )}
                </span>
                {item.shortLabel}
                {item.id === "anomalies" && anomalyCount > 0 && (
                  <span className="sr-only">, {anomalyCount} active anomalies</span>
                )}
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
