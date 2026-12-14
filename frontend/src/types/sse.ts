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
