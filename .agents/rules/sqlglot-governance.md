---
trigger: model_decision
description: "Apply whenever writing SQLGlot AST parsing, security allowlisting, FinOps SARGable rewrites, column lineage, MetricFlow semantic linting, or RedisVL semantic caching."
---

# SQLGlot Governance, FinOps Optimization & RBAC Semantic Cache Invariants

1. **SQLGlot Firewall**:
   - Parse with `sqlglot.parse(sql, read="postgres")`. Reject if `len(stmts) != 1`.
   - Root expression MUST be `exp.Select` or `exp.Union`. Reject any banned AST node (`Insert`, `Update`, `Delete`, `Drop`, `Alter`, `Create`, `Copy`, `Command`, `Transaction`) and banned functions (`pg_read_file`, `pg_ls_dir`, `pg_sleep`, `dblink`, `set_config`, `current_setting`).
2. **Scope-Accurate Table Extraction**:
   - NEVER rely on `ast.find_all(exp.Table)` alone (it conflates CTEs with physical tables). ALWAYS use `root = build_scope(ast)` and inspect `scope.selected_sources.items()` filtering `isinstance(source, exp.Table)`.
3. **PII & Star Expansion**:
   - Call `qualify(ast, schema=warehouse_schema, dialect="postgres")` to expand `SELECT *` and resolve column provenance. Block or deterministically mask `dim_customers.(full_name|email|phone_number)` whenever `user.pii_cleared` is `False`.
4. **FinOps SARGable Rewrites**:
   - Detect `EXTRACT(YEAR|MONTH FROM col)` and `DATE_TRUNC(...)` predicates on partition key `sale_date` and rewrite to half-open intervals (`sale_date >= DATE 'YYYY-MM-DD' AND sale_date < DATE 'YYYY-MM-DD'`).
   - Capture `EXPLAIN (FORMAT JSON)` before and after rewriting to verify `Subplans Removed` and calculate simulated CU-second savings.
5. **RBAC-Partitioned RedisVL Cache**:
   - Initialize `AsyncSemanticCache` with `filterable_fields=[{"name": "role", "type": "tag"}, {"name": "region_hash", "type": "tag"}, {"name": "pii_cleared", "type": "tag"}, {"name": "schema_version", "type": "tag"}]`.
   - Every `acheck()` and `astore()` MUST pass all four `Tag(...)` filters.
