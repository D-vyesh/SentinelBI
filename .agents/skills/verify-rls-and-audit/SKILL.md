---
name: verify-rls-and-audit
description: >-
  Executes SentinelBI's adversarial security verification suite testing SQL
  injection blocking, cross-region RLS isolation, pooled connection non-leakage,
  PII masking, Redis semantic cache isolation, and audit ledger TRUNCATE/tamper
  detection.
---

# Verify Defense-in-Depth Security & Audit Integrity

## Steps

1. Run `uv run pytest backend/tests/security/ -v` executing real PostgreSQL tests (no mocked DB for RLS).
2. Verify all mandatory assertions pass:
   - Stacked SQLi (`SELECT 1; DROP TABLE fact_sales`), `COPY TO PROGRAM`, `pg_read_file`, and `pg_sleep` are rejected by SQLGlot AST allowlist.
   - Executing queries without `app.allowed_regions` returns 0 rows.
   - Alternating concurrent requests between `Global_VP` and `APAC_Manager` over a shared pool never leak cross-region rows.
   - Non-PII persona querying `SELECT * FROM dim_customers` is blocked or masked on email/phone/name.
   - Similar prompts from `Global_VP` and `APAC_Manager` never cross-hit in RedisVL `AsyncSemanticCache`.
   - Direct `UPDATE`, `DELETE`, and `TRUNCATE` on `audit.query_ledger` all raise database trigger exceptions.
   - `/api/v1/audit/verify` returns `valid: true` on intact ledger and detects simulated corruption on a test clone.
3. Delegate final inspection to `security-rls-auditor` subagent (and `security-diff-reviewer` for git diff checks).
