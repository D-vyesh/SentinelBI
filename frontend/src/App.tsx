/**
 * Purpose:
 *   Root SentinelBI Executive BI Cockpit layout orchestrating the Top Governance Bar
 *   and the four cockpit views: Copilot Workspace, Proactive Anomalies, CertyFAST
 *   Governance & Lineage, and Tamper-Evident Audit Ledger.
 */
import { AnomaliesPanel } from "@/components/anomalies/AnomaliesPanel";
import { AuditLedgerTab } from "@/components/audit/AuditLedgerTab";
import { CopilotWorkspace } from "@/components/copilot/CopilotWorkspace";
import { GovernanceLineageTab } from "@/components/governance/GovernanceLineageTab";
import { TopGovernanceBar } from "@/components/layout/TopGovernanceBar";
import { useCockpitStore } from "@/stores/cockpitStore";

export function App(): React.ReactElement {
  const activeTab = useCockpitStore((s) => s.activeTab);

  return (
    <div className="min-h-screen bg-background text-foreground">
      <TopGovernanceBar />

      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {activeTab === "copilot" && <CopilotWorkspace />}
        {activeTab === "anomalies" && <AnomaliesPanel />}
        {activeTab === "governance" && <GovernanceLineageTab />}
        {activeTab === "audit" && <AuditLedgerTab />}
      </main>
    </div>
  );
}

export default App;
