---
trigger: glob
globs: "*.sql, **/*.sql, **/*schema*, **/*migration*, **/*query*"
description: "Read-only PostgreSQL exploration, parameterized BI SQL generation, and safe expand-and-contract migration invariants."
---

# SQL & Read-Only PostgreSQL Rules

1. **Read-Only Discovery**:
   - Use the lazy `postgres-sentinel-ro` MCP (`call_mcp_tool`) to inspect schemas, row estimates, indexes, and `EXPLAIN` plans.
   - Always include an explicit `LIMIT` (e.g., `LIMIT 100`) on exploratory `SELECT` queries. Avoid `EXPLAIN ANALYZE` on untested queries against large production tables; start with `EXPLAIN` (`ANALYZE` off).
2. **Injection-Proof Query Construction**:
   - Never construct SQL using Python f-strings, JS template literals, or string concatenation with user or LLM-supplied values. Always use bound parameters (`$1`, `%s`, or parameterized ORM queries) and validate identifiers (table/column/schema names) against a catalog allowlist retrieved from `postgres-sentinel-ro`.
3. **Safe Schema Migrations**:
   - Use expand-and-contract phases for any schema migration script: never drop or rename live columns in a single deployment, and use `CREATE INDEX CONCURRENTLY` on large PostgreSQL tables.
   - Destructive SQL (`DROP TABLE`, `DROP SCHEMA`, `TRUNCATE`, un-scoped `DELETE`) is strictly prohibited without an approved Implementation Plan and explicit user confirmation.
4. **Version-Verified Drivers**:
   - Check `context7-docs` MCP before writing ORM, SQLAlchemy, `psycopg`, `asyncpg`, `pg`, or Drizzle/Prisma queries so dialect and pool options match the installed version.
