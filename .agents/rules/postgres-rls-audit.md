---
trigger: model_decision
description: "Apply whenever creating or modifying PostgreSQL schemas, Alembic migrations, Row-Level Security policies, connection pool context, or the tamper-evident audit ledger."
---

# PostgreSQL FORCE RLS, Partitioning, and Tamper-Evident Audit Invariants

1. **FORCE Row-Level Security**:
   - Every regional/tenant table (`fact_sales`, `fact_inventory`, `dim_stores`, `dim_customers`, `price_promo_history`, `anomaly_alerts`) AND every `fact_sales_YYYY_MM` child partition MUST have BOTH `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`, plus `REVOKE ALL` on direct child partitions from `PUBLIC`, `sentinel_app`, and `sentinel_reader`.
   - Authorized full-warehouse batch jobs (`seed.py`, `sync_iceberg.py`) running under non-superuser roles (e.g., `azure_pg_admin`) MUST explicitly set transaction-local `app.allowed_regions` and fail fast on `0` source rows before mutating downstream snapshots.
2. **Fail-Closed Policy Syntax**:
   - Policies MUST read context via `NULLIF(current_setting('app.allowed_regions', true), '')` so missing session context evaluates to `NULL` and returns 0 rows.
3. **Pool-Safe Transaction Context**:
   - NEVER use session-level `SET app.allowed_regions = ...` or `set_config(..., false)`.
   - ALWAYS validate region tokens (`^[A-Z0-9_]{1,16}$`), run inside an explicit transaction block with `SELECT set_config('app.allowed_regions', $1, true)`, and immediately verify the active setting in the same transaction before running analytical SQL. Block `set_config` in SQLGlot allowlisting since PostgreSQL permits it inside read-only transactions.
4. **Least-Privilege Query Role & Plan Cache Isolation**:
   - Analytical SQL executes ONLY under role `sentinel_reader` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`) configured with:
     - `ALTER ROLE sentinel_reader SET default_transaction_read_only = on;`
     - `ALTER ROLE sentinel_reader SET statement_timeout = '8000ms';`
     - `ALTER ROLE sentinel_reader SET plan_cache_mode = force_custom_plan;`
5. **Tamper-Evident Audit Ledger (`audit.query_ledger`)**:
   - Dedicated `audit` schema owned by `NOLOGIN` role `audit_owner`; `REVOKE ALL ON SCHEMA audit, audit.query_ledger FROM PUBLIC, sentinel_reader;`, `REVOKE UPDATE, DELETE, TRUNCATE ON audit.query_ledger FROM PUBLIC, sentinel_app;`, and enforce `UNIQUE (prev_hash)`.
   - Attach BOTH a `BEFORE UPDATE OR DELETE ... FOR EACH ROW` reject trigger AND a `BEFORE TRUNCATE ... FOR EACH STATEMENT` reject trigger, both hardened via `ALTER TABLE audit.query_ledger ENABLE ALWAYS TRIGGER ...`.
   - Before reading the chain head hash during insert, ALWAYS execute `SELECT pg_advisory_xact_lock(hashtext('sentinelbi_audit_chain'))` inside the insert transaction to prevent concurrent chain forks.
   - Hash a canonical pipe-delimited UTF-8 string using keyed HMAC-SHA256: reject `|` in header fields via Pydantic regexes, bind `executed_sql` and canonical sorted JSON `metadata` via SHA-256 hex digests (never raw JSONB formatting), and return `valid=False` (never crash on `ValidationError`) in `verify_audit_chain`.
   - Execute destructive `UPDATE`/`DELETE`/`TRUNCATE` audit trigger tests exclusively inside an ephemeral test database; inspect the primary database strictly via read-only catalog checks (`pg_trigger.tgenabled = 'A'`, `has_table_privilege`).
