/**
 * Purpose:
 *   Plain-language explanations of the seven governed pipeline checkpoints, keyed by
 *   LangGraph stage id. Used by the Copilot empty state and stage tooltips.
 */
export const STAGE_GUIDE: Record<string, string> = {
  intent_and_cache:
    "Reads the question and reuses a recent answer only if it was made for the same access scope.",
  schema_pruner:
    "Finds the handful of tables, columns, and KPIs that are relevant to the question.",
  nl2sql_compiler:
    "Writes SQL against the governed semantic layer, retrying with feedback if it fails.",
  firewall_and_finops:
    "Blocks unsafe statements and PII leaks, then rewrites expensive query plans.",
  rls_executor:
    "Runs the query under row-level security, so only your regions are returned.",
  viz_and_narrative:
    "Chooses a chart and writes a short summary of what the numbers show.",
  audit_and_cache:
    "Signs the run into the tamper-evident ledger and caches it for your scope.",
};
