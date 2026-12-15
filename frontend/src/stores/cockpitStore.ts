/**
 * Purpose:
 *   Centralized Zustand store for the SentinelBI Executive Cockpit.
 *
 * Responsibilities:
 *   - Tracks active governance persona, workspace navigation tab, and SQL Diff Drawer state.
 *   - Manages conversational Copilot turns populated incrementally from SSE events.
 *   - Bridges Anomaly "Investigate in Copilot" actions seamlessly to the streaming workspace.
 */
import { create } from "zustand";

import { activateTokenForPersona } from "@/lib/api";
import type { AnomalyAlertItem } from "@/types/api";
import type { PersonaId } from "@/types/personas";
import {
  LANGGRAPH_STAGES,
  type AuditReceiptData,
  type ChartSpecData,
  type DataRowsData,
  type ReasoningTraceEntry,
  type SentinelSseEvent,
  type SqlDiffData,
  type StageStateItem,
  type StreamErrorData,
} from "@/types/sse";

export type CockpitTab = "copilot" | "anomalies" | "governance" | "audit";

export interface CopilotTurn {
  id: string;
  prompt: string;
  persona: PersonaId;
  createdAt: string;
  isStreaming: boolean;
  stages: StageStateItem[];
  reasoningTrace: ReasoningTraceEntry[];
  sqlDiff: SqlDiffData | null;
  dataRows: DataRowsData | null;
  chartSpec: ChartSpecData | null;
  narrative: string;
  auditReceipt: AuditReceiptData | null;
  error: StreamErrorData | null;
  requestId: string | null;
  cacheHit: boolean;
  aborted: boolean;
}

function createInitialStages(): StageStateItem[] {
  return LANGGRAPH_STAGES.map((s) => ({
    stage: s.id,
    label: s.label,
    shortLabel: s.shortLabel,
    status: "pending",
  }));
}

interface CockpitState {
  activePersona: PersonaId;
  activeTab: CockpitTab;
  draftPrompt: string;
  pendingInvestigation: { id: string; prompt: string } | null;
  turns: CopilotTurn[];
  sqlDrawerTurnId: string | null;
  threadId: string;
  authModalOpen: boolean;
  authVersion: number;

  setActivePersona: (persona: PersonaId) => void;
  setActiveTab: (tab: CockpitTab) => void;
  setDraftPrompt: (prompt: string) => void;
  openSqlDrawer: (turnId: string | null) => void;
  setAuthModalOpen: (open: boolean) => void;
  bumpAuthVersion: () => void;
  clearTurns: () => void;

  startTurn: (prompt: string, persona: PersonaId) => string;
  applySseEvent: (turnId: string, event: SentinelSseEvent) => void;
  failTurn: (turnId: string, message: string, code?: string) => void;
  completeTurn: (turnId: string, aborted?: boolean) => void;

  investigateAnomaly: (anomaly: AnomalyAlertItem) => void;
  consumePendingInvestigation: () => void;
}

export const useCockpitStore = create<CockpitState>((set) => ({
  activePersona: "Global_VP",
  activeTab: "copilot",
  draftPrompt: "",
  pendingInvestigation: null,
  turns: [],
  sqlDrawerTurnId: null,
  threadId: `cockpit-${Date.now().toString(36)}`,
  authModalOpen: false,
  authVersion: 0,

  setActivePersona: (persona) => {
    activateTokenForPersona(persona);
    set({
      activePersona: persona,
      threadId: `cockpit-${persona}-${Date.now().toString(36)}`,
    });
  },

  setActiveTab: (tab) => set({ activeTab: tab }),

  setDraftPrompt: (draftPrompt) => set({ draftPrompt }),

  openSqlDrawer: (sqlDrawerTurnId) => set({ sqlDrawerTurnId }),

  setAuthModalOpen: (authModalOpen) => set({ authModalOpen }),

  bumpAuthVersion: () =>
    set((state) => ({ authVersion: state.authVersion + 1 })),

  clearTurns: () => set({ turns: [], sqlDrawerTurnId: null }),

  startTurn: (prompt, persona) => {
    const id = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const newTurn: CopilotTurn = {
      id,
      prompt,
      persona,
      createdAt: new Date().toISOString(),
      isStreaming: true,
      stages: createInitialStages(),
      reasoningTrace: [],
      sqlDiff: null,
      dataRows: null,
      chartSpec: null,
      narrative: "",
      auditReceipt: null,
      error: null,
      requestId: null,
      cacheHit: false,
      aborted: false,
    };
    set((state) => ({
      turns: [newTurn, ...state.turns],
    }));
    return id;
  },

  applySseEvent: (turnId, event) =>
    set((state) => ({
      turns: state.turns.map((turn) => {
        if (turn.id !== turnId) return turn;
        const now = new Date().toISOString();

        switch (event.event) {
          case "stage_update": {
            const exists = turn.stages.some(
              (s) => s.stage === event.data.stage,
            );
            const nextStages: StageStateItem[] = exists
              ? turn.stages.map((s) =>
                  s.stage === event.data.stage
                    ? {
                        ...s,
                        status: event.data.status,
                        detail: event.data.detail ?? s.detail,
                        updatedAt: now,
                      }
                    : s,
                )
              : [
                  ...turn.stages,
                  {
                    stage: event.data.stage,
                    label: event.data.stage,
                    shortLabel: event.data.stage,
                    status: event.data.status,
                    detail: event.data.detail,
                    updatedAt: now,
                  },
                ];

            const traceItem: ReasoningTraceEntry = {
              id: `${turn.id}-trace-${turn.reasoningTrace.length + 1}`,
              timestamp: now,
              stage: event.data.stage,
              status: event.data.status,
              detail: event.data.detail,
            };

            return {
              ...turn,
              stages: nextStages,
              reasoningTrace: [...turn.reasoningTrace, traceItem],
            };
          }

          case "sql_diff":
            return { ...turn, sqlDiff: event.data };

          case "data_rows":
            return { ...turn, dataRows: event.data };

          case "chart_spec":
            return { ...turn, chartSpec: event.data };

          case "token":
            return {
              ...turn,
              narrative: `${turn.narrative}${event.data.text}`,
            };

          case "audit_receipt":
            return { ...turn, auditReceipt: event.data };

          case "error":
            return {
              ...turn,
              error: event.data,
              isStreaming: false,
            };

          case "done":
            return {
              ...turn,
              requestId: event.data.request_id,
              cacheHit: event.data.cache_hit,
              isStreaming: false,
            };
        }
      }),
    })),

  failTurn: (turnId, message, code = "stream_error") =>
    set((state) => ({
      turns: state.turns.map((turn) =>
        turn.id === turnId
          ? {
              ...turn,
              isStreaming: false,
              error: { code, message },
            }
          : turn,
      ),
    })),

  completeTurn: (turnId, aborted = false) =>
    set((state) => ({
      turns: state.turns.map((turn) =>
        turn.id === turnId
          ? {
              ...turn,
              isStreaming: false,
              aborted,
            }
          : turn,
      ),
    })),

  investigateAnomaly: (anomaly) => {
    const prompt = `Investigate the ${anomaly.severity} anomaly for ${anomaly.region_code} (${anomaly.dimension_label}) on ${anomaly.anomaly_date}: ${anomaly.metric_name} reached ${anomaly.observed_value.toLocaleString()} (baseline ${anomaly.baseline_mean.toLocaleString()}, z-score ${anomaly.z_score.toFixed(2)}). Break down the underlying daily trend, top contributing categories or warehouses, and root cause.`;
    set({
      activeTab: "copilot",
      draftPrompt: prompt,
      pendingInvestigation: {
        id: `inv-${anomaly.alert_id}-${Date.now()}`,
        prompt,
      },
    });
  },

  consumePendingInvestigation: () => set({ pendingInvestigation: null }),
}));
