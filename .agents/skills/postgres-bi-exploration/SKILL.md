---
name: postgres-bi-exploration
description: >-
  Guides safe, read-only PostgreSQL schema discovery, query profiling, and
  analytical SQL authoring via lazy postgres-sentinel-ro MCP tools. Use when
  inspecting tables, columns, cardinality, or tuning BI queries. Don't use
  for schema migrations or DDL/DML writes (use plan-milestone first).
---

# Read-Only PostgreSQL BI Exploration Playbook

Follow this procedure when investigating SentinelBI warehouse schemas or authoring analytical queries.

## Steps

1. **Inspect Lazy MCP Schemas First**:
   - Locate cached schemas in `<appDataDir>/mcp/postgres-sentinel-ro/` via `read_file` before invoking `call_mcp_tool` with `ServerName: "postgres-sentinel-ro"`.
2. **Discover Catalog Metadata Safely**:
   - List schemas and tables first; inspect column types, foreign keys, and indexes before writing joins.
   - Check estimated row counts (`pg_class.reltuples`) before scanning large fact tables.
3. **Run Bounded Exploratory Queries**:
   - Always include an explicit `LIMIT` (default `LIMIT 50` or `LIMIT 100`) on sample queries.
   - Prefix expensive aggregations with `EXPLAIN` (keep `ANALYZE` off until cost is verified reasonable).
   - Never use multi-statement SQL (`;`), `COMMIT`, or write/DDL statements (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `TRUNCATE`, `ALTER`, `CREATE`).
4. **Verify Driver & Parameterization Syntax**:
   - Query `context7-docs` MCP for the exact PostgreSQL driver/ORM used in SentinelBI (`psycopg`, `asyncpg`, `sqlalchemy`, `pg`, `prisma`, etc.) and bind every dynamic filter via query parameters (`$1`, `%s`).
5. **Document Findings**:
   - Record verified table names, join keys, and query plans in your Implementation Plan or response—never assume unverified column names.
