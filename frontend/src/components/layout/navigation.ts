/**
 * Purpose:
 *   Single source of truth for cockpit navigation destinations, shared by the
 *   desktop sidebar, the mobile tab bar, and document titles.
 */
import {
  FileLock2,
  GitBranch,
  MessageSquareText,
  Radar,
  type LucideIcon,
} from "lucide-react";

import type { CockpitTab } from "@/stores/cockpitStore";

export interface NavItem {
  id: CockpitTab;
  label: string;
  shortLabel: string;
  description: string;
  icon: LucideIcon;
}

export const NAV_ITEMS: readonly NavItem[] = [
  {
    id: "copilot",
    label: "Copilot",
    shortLabel: "Copilot",
    description: "Ask governed questions in plain language",
    icon: MessageSquareText,
  },
  {
    id: "anomalies",
    label: "Anomalies",
    shortLabel: "Anomalies",
    description: "Statistical alerts in your regions",
    icon: Radar,
  },
  {
    id: "governance",
    label: "Governance & lineage",
    shortLabel: "Governance",
    description: "Semantic-layer health and metric provenance",
    icon: GitBranch,
  },
  {
    id: "audit",
    label: "Audit ledger",
    shortLabel: "Audit",
    description: "Tamper-evident record of every query",
    icon: FileLock2,
  },
];

export const NAV_ITEM_BY_ID: Record<CockpitTab, NavItem> = {
  copilot: NAV_ITEMS[0],
  anomalies: NAV_ITEMS[1],
  governance: NAV_ITEMS[2],
  audit: NAV_ITEMS[3],
};
