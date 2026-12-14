---
name: seed-retail-warehouse
description: >-
  Runs Alembic migrations, creates 24 monthly fact_sales partitions, configures
  FORCE RLS roles and audit triggers, seeds 500,050 sales rows + 864,000
  inventory rows + 3 statistical anomalies, indexes hybrid embeddings, and
  writes an Apache Iceberg snapshot.
---

# Seed SentinelBI Retail Warehouse & Lakehouse

## Steps

1. Verify Postgres 18 and Redis 8 containers are healthy (`docker compose ps`).
2. Execute `uv run alembic upgrade head` to create star schema tables, 24 monthly partitions (`2025-01` to `2026-12`), `FORCE ROW LEVEL SECURITY` policies, `sentinel_reader` role (`plan_cache_mode = force_custom_plan`), and `audit.query_ledger` triggers (`UPDATE`/`DELETE` + `BEFORE TRUNCATE`, `ENABLE ALWAYS`).
3. Run `uv run python -m app.db.seed --seed 42` (binding `app.allowed_regions = 'APAC,EMEA,NA,LATAM'` in-transaction so non-superusers pass `FORCE RLS`) to generate deterministic retail data (4 regions, 48 stores, 500 SKUs, 25k customers, 500,050 sales, 864,000 inventory snapshots) plus the 3 calibrated anomalies (APAC margin drop, EMEA stockout spike, NA demand surge).
4. Run `ANALYZE` across all partitions so PostgreSQL planner statistics reflect real row counts.
5. Run `uv run python -m app.semantic.indexer` to populate `semantic_catalog_embeddings` (`HNSW` + `'english'` and `'simple'` `tsvector` GIN indexes); the indexer refuses to run unless CertyFAST passes, and must be re-run whenever `EMBEDDING_PROVIDER` changes.
6. Run `uv run python -m app.lakehouse.sync_iceberg` to export `region_code` + `month(sale_date)` partitioned Parquet into the local PyIceberg SQLite catalog (requiring `pyiceberg-core`, explicit `app.allowed_regions`, and a non-zero source check) and verify DuckDB 2.0 parity via `iceberg_scan(?)` directly against the normalized `.metadata.json` path (**do not** pass `allow_moved_paths=true` when targeting a `.metadata.json` file path, and strip `file:///` cleanly on Windows drive paths).
