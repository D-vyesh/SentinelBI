/**
 * Purpose:
 *   Persistent Top Governance Bar displaying live API health, Demo Persona Switcher,
 *   active RLS region scope, PII clearance status, and cockpit navigation tabs.
 */
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  FileLock2,
  GitBranch,
  Globe2,
  Lock,
  MessageSquareText,
  ShieldCheck,
  Unlock,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { fetchHealth } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useCockpitStore, type CockpitTab } from "@/stores/cockpitStore";
import {
  PERSONAS,
  getPersonaDefinition,
  type PersonaId,
} from "@/types/personas";

const NAV_TABS: ReadonlyArray<{
  id: CockpitTab;
  label: string;
  shortLabel: string;
  icon: typeof MessageSquareText;
}> = [
  {
    id: "copilot",
    label: "Copilot Workspace",
    shortLabel: "Copilot",
    icon: MessageSquareText,
  },
  {
    id: "anomalies",
    label: "Proactive Anomalies",
    shortLabel: "Anomalies",
    icon: AlertTriangle,
  },
  {
    id: "governance",
    label: "CertyFAST Governance & Lineage",
    shortLabel: "Governance",
    icon: GitBranch,
  },
  {
    id: "audit",
    label: "Audit Ledger",
    shortLabel: "Audit Ledger",
    icon: FileLock2,
  },
];

export function TopGovernanceBar(): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const activeTab = useCockpitStore((s) => s.activeTab);
  const setActivePersona = useCockpitStore((s) => s.setActivePersona);
  const setActiveTab = useCockpitStore((s) => s.setActiveTab);

  const personaMeta = getPersonaDefinition(activePersona);

  const healthQuery = useQuery({
    queryKey: ["system", "health"],
    queryFn: fetchHealth,
    refetchInterval: 30_000,
    retry: 1,
  });

  const isHealthy = healthQuery.data?.status === "ok";

  return (
    <header className="sticky top-0 z-30 border-b border-border bg-card/95 backdrop-blur-xs">
      <div className="mx-auto max-w-7xl px-4 sm:px-6">
        {/* Top Row: Brand, Health, Persona Switcher, RLS & PII Pills */}
        <div className="flex flex-col gap-3 py-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-xs">
                <ShieldCheck className="h-5 w-5" aria-hidden="true" />
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <h1 className="text-base font-semibold tracking-tight text-foreground sm:text-lg">
                    SentinelBI Executive Cockpit
                  </h1>
                  <Badge
                    variant={
                      healthQuery.isPending
                        ? "outline"
                        : isHealthy
                          ? "success"
                          : "destructive"
                    }
                    className="gap-1.5 font-medium"
                    aria-live="polite"
                  >
                    <Activity className="h-3 w-3" aria-hidden="true" />
                    {healthQuery.isPending
                      ? "API Checking"
                      : isHealthy
                        ? "API Online"
                        : "API Offline"}
                  </Badge>
                </div>
                <p className="text-xs text-muted-foreground">
                  Governed Conversational BI · FORCE RLS · FinOps SQL Firewall
                </p>
              </div>
            </div>
          </div>

          {/* Demo Persona Switcher + Security Context Pills */}
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="flex items-center gap-2">
              <label
                htmlFor="persona-switcher"
                className="text-xs font-medium text-muted-foreground"
              >
                Persona
              </label>
              <select
                id="persona-switcher"
                aria-label="Demo Persona Switcher"
                value={activePersona}
                onChange={(e) => setActivePersona(e.target.value as PersonaId)}
                className="h-8 rounded-md border border-border bg-background px-2.5 text-xs font-semibold text-foreground shadow-2xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {PERSONAS.map((persona) => (
                  <option key={persona.id} value={persona.id}>
                    {persona.label}
                  </option>
                ))}
              </select>
            </div>

            <div
              className="flex flex-wrap items-center gap-1.5"
              aria-label="Active governance scope"
            >
              <Badge variant="outline" className="gap-1 bg-muted/50">
                <Globe2 className="h-3 w-3 text-primary" aria-hidden="true" />
                <span>RLS: {personaMeta.allowedRegions}</span>
              </Badge>
              <Badge
                variant={personaMeta.piiCleared ? "info" : "warning"}
                className="gap-1"
              >
                {personaMeta.piiCleared ? (
                  <Unlock className="h-3 w-3" aria-hidden="true" />
                ) : (
                  <Lock className="h-3 w-3" aria-hidden="true" />
                )}
                <span>
                  {personaMeta.piiCleared ? "PII: Cleared" : "PII: Masked"}
                </span>
              </Badge>
            </div>
          </div>
        </div>

        {/* Navigation Tab Bar */}
        <nav
          aria-label="Cockpit workspace views"
          className="-mb-px flex gap-1 overflow-x-auto pt-1"
        >
          {NAV_TABS.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                aria-current={isActive ? "page" : undefined}
                className={cn(
                  "inline-flex shrink-0 items-center gap-2 border-b-2 px-3.5 py-2.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:text-sm",
                  isActive
                    ? "border-primary text-primary"
                    : "border-transparent text-muted-foreground hover:border-border hover:text-foreground",
                )}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span className="hidden sm:inline">{tab.label}</span>
                <span className="sm:hidden">{tab.shortLabel}</span>
              </button>
            );
          })}
        </nav>
      </div>
    </header>
  );
}
