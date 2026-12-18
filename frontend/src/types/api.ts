/**
 * Purpose:
 *   TypeScript contracts for SentinelBI REST API endpoints (`/health`, `/anomalies`,
 *   `/semantic`, and `/audit`).
 */

export interface HealthResponse {
  status: string;
  service: string;
  environment?: string;
  llm_provider?: string;
  llm_failover_active?: boolean;
  llm_chain?: string[];
}

export interface AuthStatusResponse {
  auth_required: boolean;
  passcode_login_enabled: boolean;
  environment: string;
}

export interface AuthSessionResponse {
  active_persona: string;
  token: string;
  expires_at: number;
  persona_tokens: Record<string, string>;
}

export interface AnomalyAlertItem {
  alert_id: number;
  detected_at: string;
  anomaly_date: string;
  region_code: string;
  metric_name: string;
  dimension_label: string;
  observed_value: number;
  baseline_mean: number;
  baseline_stddev: number;
  z_score: number;
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | string;
  summary: string;
  status: string;
}

export interface AnomaliesListResponse {
  items: AnomalyAlertItem[];
  total: number;
  allowed_regions: string;
}

export interface AnomalyScanRequest {
  z_threshold?: number;
  window_days?: number;
  generate_narratives?: boolean;
  persist?: boolean;
}

export interface AnomalyScanResponse {
  scanned_regions: string[];
  window_days: number;
  z_threshold: number;
  detected_count: number;
  persisted_count: number;
  anomalies: AnomalyAlertItem[];
}

export interface GovernanceCategoryScore {
  category: string;
  score: number;
  max_score: number;
  error_count: number;
  warning_count: number;
  info_count: number;
}

export interface GovernanceFinding {
  category: string;
  severity: "ERROR" | "WARNING" | "INFO";
  rule_id: string;
  location: string;
  message: string;
  remediation: string;
}

export interface LineageNode {
  node_id: string;
  node_type: "physical_column" | "intermediate" | "measure" | "metric";
  label: string;
  table_name: string | null;
  column_name: string | null;
  expression_sql: string;
}

export interface LineageEdge {
  source: string;
  target: string;
  relation: string;
}

export interface MetricLineage {
  metric_name: string;
  metric_label: string;
  metric_type: string;
  compiled_sql: string;
  upstream_columns: string[];
  upstream_tables: string[];
  time_dimension_column: string | null;
  node_ids: string[];
}

export interface LineageDAG {
  nodes: LineageNode[];
  edges: LineageEdge[];
  metrics: Record<string, MetricLineage>;
  column_to_metrics: Record<string, string[]>;
}

export interface GovernanceReport {
  health_score: number;
  max_score: number;
  passed: boolean;
  error_count: number;
  warning_count: number;
  info_count: number;
  model_count: number;
  measure_count: number;
  governed_metric_count: number;
  categories: GovernanceCategoryScore[];
  findings: GovernanceFinding[];
  lineage_dag: LineageDAG;
  entity_edges: Array<[string, string, string, string]>;
}

export interface AuditLedgerRecord {
  seq_id: number;
  entry_id: string;
  event_ts_utc: string;
  persona: string;
  role: string;
  allowed_regions: string;
  pii_cleared: boolean;
  prompt_hash: string;
  executed_sql: string;
  status: "ALLOWED" | "BLOCKED" | "CACHED" | "ERROR" | string;
  row_count: number;
  subplans_removed: number;
  prev_hash: string;
  entry_hash: string;
  metadata: Record<string, unknown>;
}

export interface AuditLedgerPage {
  items: AuditLedgerRecord[];
  total: number;
  limit: number;
  offset: number;
}

export interface AuditVerificationResult {
  valid: boolean;
  checked_rows: number;
  head_hash: string;
  broken_seq_id: number | null;
  reason: string | null;
}
