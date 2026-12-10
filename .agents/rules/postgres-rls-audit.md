---
trigger: model_decision
description: "Apply whenever creating or modifying PostgreSQL schemas, Alembic migrations, Row-Level Security policies, connection pool context, or the tamper-evident audit ledger."
---

# PostgreSQL FORCE RLS, Partitioning, and Tamper-Evident Audit Invariants

1. **FORCE Row-Level Security**:
   - Every regional/tenant table (`fact_sales`, `fact_inventory`, `dim_stores`, `dim_customers`) MUST have BOTH `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`.
2. **Fail-Closed Policy Syntax**:
   - Policies MUST read context via `NULLIF(current_setting('app.allowed_regions', true), '')` so missing session context evaluates to `NULL` and returns 0 rows.
3. **Pool-Safe Transaction Context**:
   - NEVER use session-level `SET app.allowed_regions = ...` or `set_config(..., false)`.
   - ALWAYS run inside an explicit transaction block with `SELECT set_config('app.allowed_regions', $1, true)` and immediately verify the active setting in the same transaction before running analytical SQL.
4. **Least-Privilege Query Role & Plan Cache Isolation**:
   - Analytical SQL executes ONLY under role `sentinel_reader` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`) configured with:
     - `ALTER ROLE sentinel_reader SET default_transaction_read_only = on;`
     - `ALTER ROLE sentinel_reader SET statement_timeout = '8000ms';`
     - `ALTER ROLE sentinel_reader SET plan_cache_mode = force_custom_plan;`
5. **Tamper-Evident Audit Ledger (`audit.query_ledger`)**:
   - Dedicated `audit` schema owned by `NOLOGIN` role `audit_owner`; `REVOKE UPDATE, DELETE, TRUNCATE ON audit.query_ledger FROM PUBLIC, sentinel_app, sentinel_reader;`.
   - Attach BOTH a `BEFORE UPDATE OR DELETE ... FOR EACH ROW` reject trigger AND a `BEFORE TRUNCATE ... FOR EACH STATEMENT` reject trigger, both hardened via `ALTER TABLE audit.query_ledger ENABLE ALWAYS TRIGGER ...`.
   - Before reading the chain head hash during insert, ALWAYS execute `SELECT pg_advisory_xact_lock(hashtext('sentinelbi_audit_chain'))` inside the insert transaction to prevent concurrent chain forks.
   - Hash a canonical pipe-delimited UTF-8 string (never raw JSONB columns) using keyed HMAC-SHA256.
