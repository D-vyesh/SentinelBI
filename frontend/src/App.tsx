/**
 * Purpose:
 *   Root SentinelBI Executive BI Cockpit shell orchestrating the navigation rail,
 *   governance top bar, mobile tab bar, and the four cockpit views: Copilot
 *   Workspace, Proactive Anomalies, Semantic Governance & Lineage, and the
 *   Tamper-Evident Audit Ledger.
 */
import { useEffect } from "react";

import { AnomaliesPanel } from "@/components/anomalies/AnomaliesPanel";
import { AuditLedgerTab } from "@/components/audit/AuditLedgerTab";
import { CopilotWorkspace } from "@/components/copilot/CopilotWorkspace";
import { GovernanceLineageTab } from "@/components/governance/GovernanceLineageTab";
import { AuthGateModal } from "@/components/layout/AuthGateModal";
import { MobileNav } from "@/components/layout/MobileNav";
import { NAV_ITEM_BY_ID } from "@/components/layout/navigation";
import { Sidebar } from "@/components/layout/Sidebar";
import { TopBar } from "@/components/layout/TopBar";
import { useCockpitStore } from "@/stores/cockpitStore";

export function App(): React.ReactElement {
  const activeTab = useCockpitStore((s) => s.activeTab);

  useEffect(() => {
    document.title = `${NAV_ITEM_BY_ID[activeTab].label} – SentinelBI`;
    // Each view starts at its header instead of inheriting the previous scroll offset.
    window.scrollTo({ top: 0 });
  }, [activeTab]);

  return (
    <div className="min-h-dvh text-ink">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-[60] focus:rounded-lg focus:bg-surface focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:shadow-float"
      >
        Skip to content
      </a>

      <Sidebar />

      <div className="flex min-h-dvh flex-col lg:pl-[var(--sidebar-width)]">
        <TopBar />

        <main
          id="main-content"
          tabIndex={-1}
          className="mx-auto w-full max-w-[90rem] flex-1 px-4 pt-6 pb-28 outline-none sm:px-6 lg:px-8 lg:pt-8 lg:pb-12"
        >
          {activeTab === "copilot" && <CopilotWorkspace />}
          {activeTab === "anomalies" && <AnomaliesPanel />}
          {activeTab === "governance" && <GovernanceLineageTab />}
          {activeTab === "audit" && <AuditLedgerTab />}
        </main>
      </div>

      <MobileNav />
      <AuthGateModal />
    </div>
  );
}

export default App;
