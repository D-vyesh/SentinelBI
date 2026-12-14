/**
 * Purpose:
 *   Discriminated union TypeScript contracts for SentinelBI Server-Sent Events (SSE).
 *
 * Responsibilities:
 *   - Mirrors every typed event emitted by FastAPI's native `fastapi.sse` chat stream
 *     (`stage_update`, `sql_diff`, `data_rows`, `chart_spec`, `token`, `audit_receipt`,
 *     `error`, `done`).
 */
import type { EChartsOption } from "echarts";

export type SentinelSseEvent =
  | {
      event: "stage_update";
      data: {
        stage: string;
        status: "pending" | "running" | "completed" | "blocked";
        detail?: string;
      };
    }
  | {
      event: "sql_diff";
      data: {
        original_sql: string;
        optimized_sql: string;
        subplans_removed: number;
        estimated_cu_saved_pct: number;
      };
    }
  | {
      event: "data_rows";
      data: {
        columns: string[];
        rows: Array<Record<string, string | number | boolean | null>>;
        row_count: number;
      };
    }
  | {
      event: "chart_spec";
      data: {
        title: string;
        option: EChartsOption;
      };
    }
  | {
      event: "token";
      data: {
        text: string;
      };
    }
  | {
      event: "audit_receipt";
      data: {
        entry_id: string;
        hmac_sha256: string;
        persona: string;
        allowed_regions: string;
      };
    }
  | {
      event: "error";
      data: {
        code: string;
        message: string;
        request_id?: string;
      };
    }
  | {
      event: "done";
      data: {
        request_id: string;
        cache_hit: boolean;
      };
    };

export type StageStatus = "pending" | "running" | "completed" | "blocked";

export interface LangGraphStageDefinition {
  id: string;
  label: string;
  shortLabel: string;
}

export const LANGGRAPH_STAGES: readonly LangGraphStageDefinition[] = [
  { id: "intent_and_cache", label: "Intent & RBAC Cache", shortLabel: "Cache" },
  { id: "schema_pruner", label: "Hybrid Schema Pruner", shortLabel: "Schema" },
  { id: "nl2sql_compiler", label: "NL2SQL Compiler", shortLabel: "Compile" },
  {
    id: "firewall_and_finops",
    label: "SQL Firewall & FinOps",
    shortLabel: "Firewall",
  },
  { id: "rls_executor", label: "FORCE RLS Executor", shortLabel: "RLS Run" },
  {
    id: "viz_and_narrative",
    label: "Viz & Narrative",
    shortLabel: "Synthesize",
  },
  { id: "audit_and_cache", label: "Audit & Cache Seal", shortLabel: "Audit" },
] as const;

export interface StageStateItem {
  stage: string;
  label: string;
  shortLabel: string;
  status: StageStatus;
  detail?: string;
  updatedAt?: string;
}

export interface ReasoningTraceEntry {
  id: string;
  timestamp: string;
  stage: string;
  status: StageStatus;
  detail?: string;
}

export type SqlDiffData = Extract<
  SentinelSseEvent,
  { event: "sql_diff" }
>["data"];
export type DataRowsData = Extract<
  SentinelSseEvent,
  { event: "data_rows" }
>["data"];
export type ChartSpecData = Extract<
  SentinelSseEvent,
  { event: "chart_spec" }
>["data"];
export type AuditReceiptData = Extract<
  SentinelSseEvent,
  { event: "audit_receipt" }
>["data"];
export type StreamErrorData = Extract<
  SentinelSseEvent,
  { event: "error" }
>["data"];

