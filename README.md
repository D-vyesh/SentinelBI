<div align="center">

# SentinelBI

### Governed Conversational BI, FinOps Optimization & Cryptographic Audit Platform

**Probabilistic AI reasoning never owns security, cost control, or audit integrity.**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](./backend/pyproject.toml)
[![FastAPI 0.135+](https://img.shields.io/badge/FastAPI-0.135%2B%20fastapi.sse-009688?logo=fastapi&logoColor=white)](./backend/app/main.py)
[![PostgreSQL 18](https://img.shields.io/badge/PostgreSQL-18%20%2B%20pgvector-4169E1?logo=postgresql&logoColor=white)](./docker-compose.yml)
[![Redis 8](https://img.shields.io/badge/Redis-8%20%2B%20RedisVL-DC382D?logo=redis&logoColor=white)](./docker-compose.yml)
[![DuckDB 2.0 + Iceberg](https://img.shields.io/badge/Lakehouse-DuckDB%202.0%20%2B%20PyIceberg-FFF000?logo=duckdb&logoColor=black)](./backend/app/lakehouse/sync_iceberg.py)
[![SQLGlot](https://img.shields.io/badge/SQL%20AST-SQLGlot%5Bc%5D%2030.x-0EA5E9)](./backend/pyproject.toml)
[![React 19 + ECharts 6](https://img.shields.io/badge/Frontend-React%2019%20%2B%20ECharts%206-61DAFB?logo=react&logoColor=black)](./frontend/package.json)
[![Azure WAF](https://img.shields.io/badge/Architecture-Azure%20WAF%20Aligned-0078D4?logo=microsoftazure&logoColor=white)](./AGENTS.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

[Project Description](#project-description) · [Architecture](#end-to-end-architecture) · [2026 Tech Stack](#authoritative-late-2026-technology-stack) · [Core Subsystems](#deep-technical-architecture) · [Capability Status](#capability-status) · [Quick Start](#quick-start) · [Verification](#verification-and-testing) · [Control Plane](#antigravity-control-plane) · [License](#license)

</div>

---

## Project Description

**SentinelBI** is an enterprise-grade, AI-native conversational Business Intelligence (BI) and FinOps analytics platform built to turn natural-language questions into **governed, cost-optimized, and cryptographically verifiable insights**—aligned with every pillar of the Azure Well-Architected Framework (WAF).

Rather than trusting an LLM with direct database access, SentinelBI isolates probabilistic reasoning behind deterministic engineering boundaries. When an executive, analyst, or regional manager asks a question in the React 19 cockpit, SentinelBI compiles the request against canonical semantic definitions, verifies every SQL AST node through a fail-closed `sqlglot[c]` firewall, rewrites non-SARGable filters via pre-execution PostgreSQL `EXPLAIN (FORMAT JSON)` plans to prune partitions before a single row is scanned, and executes strictly inside transaction-scoped `FORCE ROW LEVEL SECURITY` sessions—streaming live reasoning milestones, interactive Apache ECharts visualizations, SQL cost-savings diffs, and a keyed HMAC-SHA256 audit receipt back over native FastAPI Server-Sent Events (SSE).

| Pillar | What SentinelBI Delivers |
| :--- | :--- |
| **Governed Analytics** | Canonical business metrics and fan-out-safe joins instead of silent KPI drift across ad-hoc LLM queries |
| **Zero-Trust Isolation** | Fail-closed PostgreSQL 18 `FORCE RLS`, least-privilege `sentinel_reader` sessions, PII column guards, and 4-`Tag` RBAC Redis caching |
| **FinOps Cost Control** | Automated SARGable partition pruning across 24 monthly partitions, `SELECT *` elimination, and proactive Z-score anomaly detection |
| **Cryptographic Auditability** | Append-only, tamper-evident `audit.query_ledger` protected by `ENABLE ALWAYS` row/statement triggers and advisory-locked HMAC chains |
| **Zero-JVM Lakehouse** | Deterministic PyIceberg snapshots paired with DuckDB 2.0 `iceberg_scan` parity for local or S3-compatible REST lakehouse analytics |

---

## Why SentinelBI? — Solving Production AI-BI Failure Modes

Enterprise natural-language BI prototypes frequently fail production security and FinOps reviews for five predictable reasons: **metric drift** across ad-hoc SQL queries, **cross-tenant semantic cache leaks**, **full-table partition scans** from non-SARGable LLM date filters, **mutable audit logs** vulnerable to tampering, and **prompt-only guardrails** that collapse under SQL injection or pooled connection reuse.

**SentinelBI** solves these failure modes through a five-tier, event-driven architecture built around one strict separation of concerns:

- **Zero-Trust Security Boundary**: Analytical SQL runs under a least-privilege PostgreSQL role (`sentinel_reader`) protected by a 4-layer defense-in-depth pipeline—combining `sqlglot[c]` AST allowlisting, scope-aware PII governance, fail-closed `FORCE ROW LEVEL SECURITY` across 24 monthly partitions, and pool-safe `SET LOCAL` transaction binding.
- **FinOps-First Execution**: Before a single row is read from PostgreSQL, pre-execution `EXPLAIN (FORMAT JSON)` inspection and deterministic SQLGlot AST rewrites convert non-SARGable predicates (`EXTRACT`, `DATE_TRUNC`) into half-open range intervals that prune partitions and eliminate `SELECT *` overhead.
- **Tamper-Evident Provenance**: Every query execution receipt is serialized via PostgreSQL advisory locking (`pg_advisory_xact_lock`) and chained into an isolated, append-only `audit.query_ledger` using keyed HMAC-SHA256 over canonical pipe-delimited scalar digests—hardened against `UPDATE`, `DELETE`, `TRUNCATE`, and `session_replication_role` bypasses.
- **Zero-JVM Lakehouse Parity**: Partitioned retail fact data syncs deterministically from PostgreSQL 18 into Apache Iceberg via PyIceberg (`SQLite` catalog default or optional `MinIO` + `iceberg-rest`), enabling zero-copy DuckDB 2.0 OLAP analytics and snapshot time-travel.

---

## Capability Status

SentinelBI is built incrementally with strict Human-in-the-Loop (HITL) milestone verification. The table below distinguishes **live, test-verified capabilities** from **architected target capabilities** whose package directories and engineering invariants are already locked in [`AGENTS.md`](./AGENTS.md).

| Capability | Scope | Status | Primary Locations |
| :--- | :--- | :--- | :--- |
| **Platform Foundation** | Monorepo scaffold, FastAPI `>=0.135.0` shell + OTel ordering, typed Pydantic settings, Docker Compose, React 19 + Vite + ECharts 6 cockpit shell, GitHub Actions CI, and `.agents/` control plane | **Implemented & Verified** | [`backend/app/main.py`](./backend/app/main.py), [`backend/app/core/config.py`](./backend/app/core/config.py), [`frontend/`](./frontend), [`.github/workflows/ci.yml`](./.github/workflows/ci.yml) |
| **Retail Warehouse, Isolation & Lakehouse** | 24-partition PostgreSQL 18 retail star schema, `FORCE ROW LEVEL SECURITY`, `sentinel_reader` hardening, `audit.query_ledger` HMAC chain + triggers, deterministic `seed=42` generator (`500,050` sales / `864,000` inventory / `3` anomalies), and PyIceberg + DuckDB 2.0 parity sync | **Implemented & Verified** | [`backend/alembic/versions/`](./backend/alembic/versions), [`backend/app/db/`](./backend/app/db), [`backend/app/audit/`](./backend/app/audit), [`backend/app/lakehouse/`](./backend/app/lakehouse) |
| **Semantic Layer & CertyFAST Governance** | dbt MetricFlow v1.12+ YAML (8 semantic models, 10 governed KPIs), 5-category CertyFAST linter (**100 / 100** on live PostgreSQL), `sqlglot.lineage` column-to-metric DAG, JSON/Markdown documentation export, and `/api/v1/semantic/{lint,lineage,export}` endpoints | **Implemented & Verified** | [`semantic/`](./semantic), [`backend/app/semantic/`](./backend/app/semantic), [`backend/app/api/semantic.py`](./backend/app/api/semantic.py) |
| **Hybrid Schema Retriever** | Single-query PostgreSQL hybrid search (`pgvector` HNSW + `'english'` / `'simple'` `tsvector` via `websearch_to_tsquery` + RRF `k = 60`), 1536-dim Azure / Gemini / deterministic local embeddings, catalog indexer, and **Recall@8 &ge; 95%** on exact identifiers and executive paraphrases | **Implemented & Verified** | [`backend/app/semantic/retriever.py`](./backend/app/semantic/retriever.py), [`backend/app/semantic/indexer.py`](./backend/app/semantic/indexer.py), [`backend/app/semantic/embeddings.py`](./backend/app/semantic/embeddings.py) |
| **SQL Firewall, Semantic Cache & FinOps Optimizer** | 4-layer SQLGlot[c] firewall, Redis 8 + RedisVL 4-Tag RBAC cache, `EXPLAIN (FORMAT JSON)` SARGable rewriter, and proactive Z-score anomaly worker | **In Progress** *(Packages Scaffolded)* | [`backend/app/governance/`](./backend/app/governance), [`backend/app/finops/`](./backend/app/finops) |
| **Agent Orchestration & Streaming Cockpit** | 7-node LangGraph `StateGraph` (`AsyncPostgresSaver`), `POST /api/v1/chat/stream` via native `fastapi.sse`, `/api/v1/audit/verify`, and interactive cockpit drawers (SQL/FinOps diff, lineage, anomalies, audit verifier) | **Planned** *(SSE Types & Chart Wrapper Live)* | [`backend/app/agents/`](./backend/app/agents), [`backend/app/api/`](./backend/app/api), [`frontend/src/types/sse.ts`](./frontend/src/types/sse.ts) |
| **Cloud Deployment & Quality Gates** | Azure Bicep / `azd` IaC (Container Apps, Static Web Apps, Postgres Flexible Server, Key Vault, Monitor), 40-case golden EX + `azure-ai-evaluation` suite, and 50-user headless Locust LoadFAST CI gate | **Planned** *(Harness & Rules Defined)* | [`infra/`](./infra), [`backend/tests/evals/`](./backend/tests/evals), [`backend/tests/load/`](./backend/tests/load) |

---

## End-to-End Architecture

Every user prompt flows through a five-tier event-driven pipeline where **deterministic governance gates** wrap **probabilistic LLM synthesis** on both ingress and egress:

```mermaid
flowchart TB
    subgraph T1["Tier 1 — Executive BI Cockpit (React 19 + TypeScript)"]
        UI["Cockpit UI + Persona/RLS Switcher"]
        SSEClient["fetch() ReadableStream + eventsource-parser"]
        Viz["ResizeObserver Apache ECharts + Diff & Audit Drawers"]
        UI --> SSEClient --> Viz
    end

    subgraph T2["Tier 2 — Streaming Gateway & Cyclic Agent Orchestration"]
        GW["FastAPI >=0.135.0 (fastapi.sse EventSourceResponse)"]
        LG["LangGraph StateGraph + AsyncPostgresSaver"]
        LLM["Microsoft Foundry (azure-ai-projects 2.x) / Gemini / Groq"]
        GW <--> LG <--> LLM
    end

    subgraph T3["Tier 3 — Deterministic Governance, Caching & FinOps"]
        Cache["Redis 8 + RedisVL AsyncSemanticCache (4-Tag RBAC Pre-Filter)"]
        RRF["Hybrid Retriever (pgvector HNSW + english/simple GIN, RRF k=60)"]
        Firewall["SQLGlot[c] AST Firewall (build_scope + qualify + PII Guard)"]
        FinOps["EXPLAIN (FORMAT JSON) + SARGable Range Rewriter"]
        Linter["MetricFlow YAML + CertyFAST Linter & Lineage"]
    end

    subgraph T4["Tier 4 — Storage, Isolation & Lakehouse"]
        PG["PostgreSQL 18 (sentinel_reader + FORCE RLS + 24 Monthly Partitions)"]
        Audit["audit.query_ledger (audit_owner + HMAC-SHA256 + ALWAYS Triggers)"]
        Lake["PyIceberg SQLite / REST Catalog + DuckDB 2.0 iceberg_scan"]
    end

    subgraph T5["Tier 5 — Observability & Automated Quality Gates"]
        OTel["Azure Monitor OpenTelemetry 1.8.x (W3C Tracing)"]
        Gates["40-Case Golden EX + Azure AI Eval + LoadFAST Locust CI"]
    end

    SSEClient <-->|"POST /api/v1/chat/stream (Typed SSE)"| GW
    LG --> Cache
    LG --> RRF
    LG --> Firewall --> FinOps
    Linter -.->|"Canonical KPI Math"| RRF
    FinOps -->|"SET LOCAL app.allowed_regions"| PG
    LG -->|"pg_advisory_xact_lock + HMAC"| Audit
    PG -->|"Parquet Snapshot Parity"| Lake
    GW -.-> OTel
    Gates -.->|"CI Merge Gate"| GW
```

---

## Authoritative Late-2026 Technology Stack

SentinelBI locks exact late-2026 package versions inside [`backend/pyproject.toml`](./backend/pyproject.toml), [`frontend/package.json`](./frontend/package.json), and [`AGENTS.md`](./AGENTS.md) to eliminate dependency drift and prevent deprecated SDK hallucinations.

| Architectural Layer | Selected Late-2026 Technology | Role in SentinelBI | Deprecated Pattern / Trap Avoided |
| :--- | :--- | :--- | :--- |
| **Backend API & Streaming** | Python 3.12+, `FastAPI >=0.135.0` (`fastapi.sse`) | Async REST APIs + native `POST` SSE (`EventSourceResponse`, `ServerSentEvent`) with automatic 15s keep-alive pings and `X-Accel-Buffering: no` | Never install `sse-starlette` where native `fastapi.sse` applies; always annotate `-> AsyncIterable[ServerSentEvent]` for Rust-side serialization |
| **Agent Orchestration** | `LangGraph >=0.3` (`StateGraph`, `AsyncPostgresSaver`, `get_stream_writer`) | Cyclic NL2SQL + bounded 2-retry self-healing loop with durable Postgres checkpointing and custom SSE stage milestones | Initialize `AsyncPostgresSaver.from_conn_string(...)` inside FastAPI lifespan and call `await checkpointer.setup()` on startup |
| **LLM & Embeddings** | Microsoft Foundry (`azure-ai-projects >=2.0.0`) + `langchain-openai` (`AzureChatOpenAI`, `method="json_schema", strict=True`); Local Dev Fallback: Google AI Studio (`gemini-3.5-flash`) or Groq (`openai/gpt-oss-120b`) | Structured intent classification, NL2SQL compilation, `ChartSpec` synthesis, executive narratives, and `vector(1536)` schema embeddings | **Forbidden**: `azure-ai-inference` (retired Aug 2026) and GitHub Models (retired Jul 2026). Use `project.get_openai_client()` instead of removed `from_connection_string`. Check live console quotas before batching free-tier calls |
| **SQL AST, Lineage & Rewriting** | `sqlglot[c] >=30.0.0` (mypyc-compiled) | Read-only AST allowlist, `build_scope` / `selected_sources` physical table extraction, `qualify` star expansion, SARGable date rewrites, column lineage | **Never** install `sqlglot[rs]` (deprecated); never treat SQLGlot's lenient parser as a standalone security boundary |
| **Primary Warehouse & Vector Store** | PostgreSQL 18 + `pgvector` (`HNSW`) + `tsvector` (`GIN`) + `asyncpg` / `psycopg 3` | 24-partition retail star schema, `FORCE ROW LEVEL SECURITY`, hybrid RRF schema catalog, LangGraph checkpoints, cryptographic audit ledger | Always bind `SET LOCAL` / `set_config(..., true)` inside explicit transactions; configure `plan_cache_mode = force_custom_plan` on `sentinel_reader` |
| **Semantic Cache** | Redis 8 + `RedisVL >=0.5.0` (`AsyncSemanticCache`) | Sub-250ms semantic caching for repeated BI questions strictly partitioned by RBAC `Tag` pre-filters | Never deploy an unfiltered semantic cache; bind `role`, `region_hash`, `pii_cleared`, and `schema_version` `Tag` filters on every lookup/store |
| **Open Table Lakehouse** | DuckDB 2.0 LTS (`iceberg` extension) + `PyIceberg >=0.9.0` (SQLite catalog default; optional `MinIO` + `iceberg-rest`) | Zero-JVM Apache Iceberg analytical snapshots, Direct Lake parity, and SQL time-travel (`snapshot_from_id` / `AT (VERSION => ...)`) | DuckDB `iceberg_scan()` is read-only; use PyIceberg for local SQLite-backed writes or attach an Iceberg REST catalog (`--profile lakehouse`) for DuckDB writes |
| **Semantic Layer Spec** | dbt MetricFlow `v1.12+` YAML + Python CertyFAST linter | Single source of truth for entities, dimensions, measures, ratio/derived KPIs, and fan-out-safe join paths | Align YAML models with dbt `v1.12+` inline semantic models / Open Semantic Interchange conventions to avoid raw-DDL metric drift |
| **Frontend Cockpit** | React 19, Vite 6, TypeScript (`strict: true`), Tailwind CSS v4, shadcn/ui, Apache ECharts 6, `eventsource-parser`, Zustand, TanStack Query | Streaming BI cockpit with live reasoning timeline, `ResizeObserver` ECharts wrapper, SQL/FinOps diff viewer, lineage explorer, and audit verifier | Never use browser `EventSource` (lacks `POST` body & `Authorization` header support); consume `fetch()` `ReadableStream` via `eventsource-parser` |
| **Observability, Evals & Load** | `azure-monitor-opentelemetry >=1.8.8`, `azure-ai-evaluation >=1.3.0`, `locust >=2.32.0` | W3C distributed tracing to Application Insights, Groundedness/Relevance/EX evals, and 50-user LoadFAST CI gating | Call `configure_azure_monitor(logger_name="sentinelbi")` **before** `import fastapi` so ASGI auto-instrumentation attaches and avoids duplicate logs |
| **Cloud IaC & CI/CD** | Azure Bicep, Azure Developer CLI (`azd`), GitHub Actions, GHCR (`ghcr.io`) | Reproducible deployment to Azure Container Apps, Static Web Apps, Postgres Flexible Server, Key Vault, and Monitor | Push containers to `ghcr.io` rather than paid ACR Basic, and verify regional student/subscription resource allowances prior to provisioning |

---

## Deep Technical Architecture

<details open>
<summary><strong>1. Synthetic Retail Star Schema &amp; Apache Iceberg Lakehouse</strong> — <em>Implemented &amp; Verified</em></summary>

Modeled on enterprise retail BI and Direct Lake workloads, [`backend/app/db/seed.py`](./backend/app/db/seed.py) populates a deterministic star schema (`numpy.random.default_rng(42)`) across **4 regions** (`APAC`, `EMEA`, `NA`, `LATAM`), **48 stores** (12 per region), **500 SKUs** across 5 categories (`Electronics`, `Apparel`, `Home & Living`, `Beauty`, `Footwear`), and **25,000 synthetic customers**.

| Table | Role | Row Count | Partitioning / Indexing & Governance Highlights |
| :--- | :--- | :---: | :--- |
| `fact_sales` | Range-partitioned sales transactions | **500,050** | Declaratively partitioned into **24 monthly tables** (`fact_sales_2025_01` – `fact_sales_2026_12`); composite B-tree indexes `(sale_date, region_code)`, `(store_id, sale_date)`, `(product_id, sale_date)`; `FORCE RLS`; direct partition queries revoked |
| `fact_inventory` | Store-SKU periodic inventory snapshots | **864,000** | 48 stores × 500 SKUs × 36 snapshots (every 20 days); indexes on `(snapshot_date, region_code)` and `(store_id, product_id, snapshot_date)`; `FORCE RLS` |
| `dim_customers` | Synthetic PII customer dimension | **25,000** | Deliberately carries synthetic PII (`full_name`, `email`, `phone_number`, `loyalty_tier`) to test column-level masking/blocking; `FORCE RLS` |
| `dim_stores` | Physical & omnichannel store hub | **48** | `store_format` (`Flagship`, `Mall`, `Express`, `Outlet`); `FORCE RLS` |
| `dim_products` | Retail SKU & margin catalog | **500** | Indexed by `(category, subcategory)` |
| `dim_regions` | Operating region reference | **4** | `APAC`, `EMEA`, `NA`, `LATAM` |
| `price_promo_history` | Regional promotional price windows | **2,000** | Indexed by `(region_code, product_id, effective_from, effective_to)`; `FORCE RLS` |
| `semantic_catalog_embeddings` | Hybrid retrieval catalog | *Dynamic* | `vector(1536)` with `HNSW` (`vector_cosine_ops`) + persisted generated `'english'` & `'simple'` `tsvector` `GIN` indexes |
| `anomaly_alerts` | Calibrated Z-score alert store | **3** | Seeds 3 November 2026 anomalies: **APAC** `gross_margin_pct` drop (36%–44% promo discounts), **EMEA** `stockout_rate_pct` spike (~34% vs 4% baseline), and **NA** `monthly_net_revenue_usd` demand surge |
| `audit.query_ledger` | Tamper-evident execution log | *Append-only* | Isolated `audit` schema owned by `NOLOGIN` role `audit_owner`; HMAC-SHA256 chained |

With ~266.8 MB total modeled footprint (including indexes, vector catalog, checkpoints, and audit logs), the entire dataset fits inside **&lt;1% of Azure Database for PostgreSQL's 32 GB storage tier** while remaining large enough to verify partition pruning and index-only/index scans cleanly in `EXPLAIN` output.

#### Dual-Mode Apache Iceberg Lakehouse ([`sync_iceberg.py`](./backend/app/lakehouse/sync_iceberg.py))

Because DuckDB's path-based `iceberg_scan()` interface is read-only and direct DuckDB Iceberg writes require an attached Iceberg REST/Glue/S3 Tables catalog, SentinelBI supports two deployment profiles:

1. **Zero-JVM Default Mode** *(Local Dev & Azure Container Apps)*: `sync_fact_sales_to_iceberg()` streams PostgreSQL `fact_sales` in 100k batches via PyArrow into a `region_code` + `month(sale_date)` partitioned Iceberg table managed by PyIceberg's SQLite catalog (`lakehouse/pyiceberg_catalog.db` + `lakehouse/warehouse/`), then verifies exact `500,050`-row parity with DuckDB 2.0 `iceberg_scan('<metadata_json_path>', allow_moved_paths = true)` (and supports `snapshot_from_id` time-travel queries).
2. **Optional Full REST Catalog Profile (`--profile lakehouse`)**: Activates `minio`, `minio-init`, and `tabulario/iceberg-rest` (`:8181`) in [`docker-compose.yml`](./docker-compose.yml) so DuckDB 2.0 can attach the REST catalog directly for ACID `CREATE TABLE`, `MERGE INTO`, schema evolution, and `AT (VERSION => snapshot_id)` time-travel.

</details>

<details>
<summary><strong>2. Declarative Semantic Layer &amp; CertyFAST Governance Linter</strong> — <em>Implemented &amp; Verified</em></summary>

Generating SQL straight from raw DDL introduces silent **metric drift** when different prompts compute denominators or filters inconsistently. SentinelBI stores canonical business logic inside [`semantic/`](./semantic) following **dbt MetricFlow v1.12+** inline semantic-model YAML conventions: **8 semantic models** ([`semantic/models/`](./semantic/models)) declare entities, time/categorical dimensions, PII flags, RLS columns, and retrieval synonyms, while [`retail_metrics.yml`](./semantic/metrics/retail_metrics.yml) and model-level `metrics:` blocks define **10 governed KPIs** — `net_revenue`, `gross_margin_amt`, `gross_margin_pct`, `stockout_rate`, `avg_order_value`, `promo_discount_rate`, `yoy_revenue_growth`, `total_units_sold`, `avg_days_of_supply`, and `revenue_per_customer`.

```yaml
# semantic/metrics/retail_metrics.yml (excerpt)
metrics:
  - name: gross_margin_pct
    label: Gross Margin %
    type: ratio
    numerator: gross_margin_amt      # SUM(fact_sales.gross_margin)
    denominator: net_revenue         # NULLIF(SUM(fact_sales.net_revenue), 0)
    config:
      meta:
        is_governed_kpi: true
        unit: percent
        multiplier: 100.0
```

The loader ([`loader.py`](./backend/app/semantic/loader.py)) validates YAML against strict Pydantic v2 contracts, rejects legacy pre-v1.12 keys, and compiles every metric into PostgreSQL SQL through a SQLGlot AST allowlist (blocking multi-statement payloads, subqueries, and administrative functions such as `pg_sleep` or `pg_read_file`). Layered over the registry, the **CertyFAST Governance Linter** ([`linter.py`](./backend/app/semantic/linter.py)) computes a **0–100 Governance Health Score** (20 points per category; `-10` per error, `-4` per warning) across five deterministic gates:

1. **Schema Drift Detection**: Compiles every YAML entity, dimension, and measure against live PostgreSQL catalog metadata.
2. **Join & Fan-Out Safety**: Ensures cross-table joins follow declared foreign-to-primary entity edges without chasm traps.
3. **Unused & Undocumented Field Audits**: Flags exposed warehouse columns lacking descriptions or downstream governed metrics.
4. **Formula & Naming Standardization**: Enforces `NULLIF(..., 0)` division guards and canonical naming conventions.
5. **Column-Level Lineage Extraction**: Uses `sqlglot.optimizer.qualify.qualify()` and `sqlglot.lineage.lineage()` to map every KPI back to physical base columns and export Markdown/JSON governance documentation.

The linter is exposed through a CLI and three read-only FastAPI endpoints (each accepting `?live_db=true` to introspect the live catalog as `sentinel_reader`, with database failures sanitized to `503`):

| Endpoint | Returns |
| :--- | :--- |
| `GET /api/v1/semantic/lint` | Full CertyFAST `GovernanceReport` (health score, per-category scores, findings, entity edges) |
| `GET /api/v1/semantic/lineage?metric=<name>` | Column-to-metric provenance DAG for all governed metrics, or the subgraph for one metric (`404` if unknown, `422` on invalid names) |
| `GET /api/v1/semantic/export?format=markdown\|json` | Governance documentation as Markdown (with Mermaid ERD + lineage flowchart) or JSON |

</details>

<details>
<summary><strong>3. Hybrid Semantic Schema Retriever (pgvector + Dual tsvector + RRF)</strong> — <em>Implemented &amp; Verified</em></summary>

Dense vector embeddings alone blur exact BI identifiers (`SKU-0042`, `fact_sales`, `region_code`), whereas lexical search alone misses natural-language paraphrases (*"how profitable were electronics in Asia last quarter?"*). SentinelBI resolves both inside PostgreSQL (`semantic_catalog_embeddings`) using **three co-indexed signals** merged via **Reciprocal Rank Fusion (`k = 60`)** in a single SQL query:

- **Semantic Arm (`vector(1536)` + `HNSW`)**: Captures conceptual paraphrases across metric definitions and verified SQL exemplars.
- **Stemmed Prose Arm (`search_text_en` `'english'` `tsvector` + `GIN`)**: Matches natural-language stems reliably using `websearch_to_tsquery` (resilient to quotes, punctuation, and hyphens).
- **Exact Identifier Arm (`search_text_simple` `'simple'` `tsvector` + `GIN`)**: Preserves verbatim SKU prefixes, column identifiers, and metric keys without stemming.

$$\text{RRF}(d) = \frac{1}{60 + r_{\text{vector}}(d)} + \frac{1}{60 + r_{\text{english}}(d)} + \frac{1}{60 + r_{\text{simple}}(d)}$$

Each arm pulls the top 25 candidates (`3×` the final top-8 context window) before fusing, and an optional allowlisted `object_types` filter (`metric`, `model`, `column`, `entity`, `dimension`, `exemplar`) narrows every arm in the same single query.

- **Catalog Indexer** ([`indexer.py`](./backend/app/semantic/indexer.py)): Refuses to index unless CertyFAST passes, then embeds and atomically upserts documents for every governed metric (with canonical SQL and upstream lineage), semantic model, curated `index_in_catalog` column, and verified SQL exemplar, pruning stale entries in the same transaction.
- **Embedding Providers** ([`embeddings.py`](./backend/app/semantic/embeddings.py)): `EMBEDDING_PROVIDER=auto|azure|gemini|local` selects Microsoft Foundry (`text-embedding-3-small`), Gemini (`gemini-embedding-001` at `outputDimensionality=1536`), or a zero-cost deterministic local concept + feature-hash embedder used for reproducible CI benchmarks.
- **Verified Retrieval Quality**: Live PostgreSQL 18 tests confirm the planner uses all three indexes and that **Recall@8 &ge; 95%** holds independently for 12 exact technical identifiers (`gross_margin_pct`, `SKU-`, `SKU-0042`, `STR-APAC-01`, …) and 12 paraphrased executive questions (*"Which European stores are running out of stock right now?"*).

*Architectural note*: PostgreSQL's native `ts_rank_cd` models term frequency/proximity without corpus-wide IDF; if corpus scale later outgrows native `tsvector`, `pg_search` (ParadeDB) or `pgedge-vectorizer` drops in cleanly without modifying the application layer.

</details>

<details>
<summary><strong>4. Four-Layer SQL Firewall &amp; PostgreSQL FORCE RLS</strong> — <em>Layer 3 Live / Layers 1, 2 &amp; 4 In Progress</em></summary>

System prompts and lenient SQL parsers are never security boundaries. SentinelBI enforces a **four-layer, fail-closed pipeline** where bypassing any outer layer still fails inside PostgreSQL:

| Layer | Component | Enforced Controls | Status |
| :---: | :--- | :--- | :---: |
| **1** | **SQLGlot[c] Single-Statement Allowlist** | `sqlglot.parse(sql, read="postgres")` rejects `len(stmts) != 1`, restricts root AST to `exp.Select` / `exp.Union`, blocks DML/DDL (`Insert`, `Update`, `Delete`, `Drop`, `Alter`, `Create`, `Copy`, `Command`, `Transaction`), rejects administrative/side-channel functions (`pg_read_file`, `pg_ls_dir`, `pg_sleep`, `dblink`, `lo_import`, `set_config`, `current_setting`), and denies `pg_catalog`, `information_schema`, and `audit` access | *In Progress* |
| **2** | **Scope-Aware Table & PII Inspection** | Uses `build_scope(ast)` + `scope.selected_sources` (`isinstance(source, exp.Table)`) instead of naive `find_all(exp.Table)` (which confuses CTE aliases with physical tables), then runs `qualify(ast, schema=...)` to expand `SELECT *` and block/redact `dim_customers` PII columns (`full_name`, `email`, `phone_number`) for non-PII-cleared personas | *In Progress* |
| **3** | **PostgreSQL `FORCE RLS` & Pool Isolation** | `ENABLE` + `FORCE ROW LEVEL SECURITY` on all regional tables **and every `fact_sales_YYYY_MM` child partition** (`REVOKE ALL` on direct partitions). Analytical queries run exclusively as `sentinel_reader` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`, `default_transaction_read_only = on`, `statement_timeout = '8000ms'`, `plan_cache_mode = force_custom_plan`). [`run_in_rls_transaction`](./backend/app/db/session.py#L114-L138) opens `BEGIN`, sets `set_config('app.allowed_regions', :regions, true)`, reads back `current_setting(...)` to verify exact context binding, and fails closed (`0` rows) if unset | **Live & Verified** |
| **4** | **Row Caps & Sanitized Errors** | Injects deterministic `LIMIT 1000` when absent; [`safe_unhandled_exception_handler`](./backend/app/main.py#L71-L86) strips internal database tracebacks and correlates safe client errors with `x-request-id` | *API Handler Live / Row Cap In Progress* |

</details>

<details>
<summary><strong>5. RBAC-Partitioned Semantic Caching (Redis 8 + RedisVL)</strong> — <em>In Progress</em></summary>

Unfiltered semantic caching creates a severe **cross-tenant cache poisoning** risk: an `APAC_Manager` asking a paraphrase of an earlier `Global_VP` prompt must never receive global figures.

SentinelBI prevents cache leakage by configuring Redis 8 + RedisVL `AsyncSemanticCache` with **four mandatory atomic `Tag` pre-filters** evaluated *before* vector cosine matching (`distance_threshold=0.08`, `ttl=900s`):

```python
filter_expr = (
    (Tag("role") == user.role)
    & (Tag("region_hash") == user.region_hash)
    & (Tag("pii_cleared") == str(user.pii_cleared))
    & (Tag("schema_version") == CURRENT_SCHEMA_VERSION)
)
```

Cache hits bypass LLM inference and warehouse execution completely—supporting the **`<= 250 ms` p95 cached latency SLO**—while automatically invalidating when `schema_version` increments.

</details>

<details>
<summary><strong>6. FinOps Query Cost Optimizer &amp; Proactive Anomaly Engine</strong> — <em>Anomalies Seeded / Engine In Progress</em></summary>

#### 1. Pre-Execution `EXPLAIN (FORMAT JSON)` & SARGable Rewriting

- Detects non-SARGable temporal predicates (`WHERE EXTRACT(YEAR FROM sale_date) = 2026 AND EXTRACT(MONTH FROM sale_date) = 11` or `DATE_TRUNC('month', sale_date) = ...`) and rewrites them via SQLGlot AST into half-open ranges (`sale_date >= DATE '2026-11-01' AND sale_date < DATE '2026-12-01'`), pruning **23 of 24 monthly partitions** (`Subplans Removed`).
- Eliminates `SELECT *` projections and pushes filters into CTEs.
- Translates before/after PostgreSQL planner `Total Cost` and scanned pages into a transparent simulated cloud warehouse FinOps model (projected target on an unoptimized single-month `SELECT *` over `500,050` rows: `99.2%` scanned data drop from `66.76 MB` to `0.56 MB` and `96.0%` simulated compute reduction from `9.08` to `0.36` CU-seconds, or `$4.54` to `$0.18` per `1,000` dashboard runs):

$$\text{CU\_sec} = 0.00045 \times \text{TotalCost} + 0.012 \times \text{ScannedMB} \quad (\text{modeled at } \$0.0005 / \text{CU-second})$$

#### 2. Proactive Statistical Anomaly Worker (`|Z| >= 3.0`)

- Computes rolling 29-day baseline means and sample standard deviations across `(region_code, category)` KPIs and persists breach alerts in `anomaly_alerts` for one-click agentic root-cause drill-down against the seeded November 2026 APAC margin drop, EMEA stockout spike, and NA demand surge.

</details>

<details>
<summary><strong>7. Append-Only Tamper-Evident Cryptographic Audit Ledger</strong> — <em>Implemented &amp; Verified</em></summary>

Implemented in [`backend/app/audit/ledger.py`](./backend/app/audit/ledger.py) and [`backend/app/audit/schemas.py`](./backend/app/audit/schemas.py), `audit.query_ledger` lives in an isolated `audit` schema owned by `NOLOGIN` role `audit_owner` and enforces three production database protections:

1. **Row + Statement Mutation Triggers (`ENABLE ALWAYS`)**: Because PostgreSQL `FOR EACH ROW` triggers do not fire on `TRUNCATE`, SentinelBI attaches **both** `trg_audit_reject_row_mutation` (`BEFORE UPDATE OR DELETE ... FOR EACH ROW`) **and** `trg_audit_reject_truncate` (`BEFORE TRUNCATE ... FOR EACH STATEMENT`), each hardened with `ALTER TABLE audit.query_ledger ENABLE ALWAYS TRIGGER` (blocking `session_replication_role = replica` bypasses) alongside `REVOKE UPDATE, DELETE, TRUNCATE`.
2. **Advisory-Locked Chain Serialization**: Every insert executes `SELECT pg_advisory_xact_lock(hashtext('sentinelbi_audit_chain'))` before reading the latest `entry_hash`, preventing concurrent requests from forking the hash chain.
3. **Canonical Pipe-Delimited Keyed HMAC-SHA256**: Because PostgreSQL `JSONB` reorders object keys and normalizes numeric formatting, SentinelBI computes keyed HMAC-SHA256 (`AUDIT_HMAC_SECRET`) over an unambiguous pipe-delimited UTF-8 payload binding SHA-256 digests of `executed_sql` and sorted canonical JSON metadata:

$$H_n = \text{HMAC-SHA256}_{K}\bigl(H_{n-1} \parallel \text{entry\_id}_n \parallel t_n \parallel \text{persona}_n \parallel \text{role}_n \parallel \text{rls}_n \parallel \text{pii}_n \parallel \text{prompt}_n \parallel \text{sha256}(\text{sql}_n) \parallel \text{status}_n \parallel \text{rows}_n \parallel \text{pruned}_n \parallel \text{sha256}(\text{meta}_n)\bigr)$$

Calling `verify_audit_chain()` (to be exposed via the upcoming `/api/v1/audit/verify` endpoint) walks every row from `GENESIS_HASH` (`"0" * 64`) and pinpoints the exact `broken_seq_id` on any mutation, deletion, or metadata tamper. *Engineering note*: SentinelBI accurately characterizes this ledger as **append-only and tamper-evident** (external write-once anchoring to Azure Blob WORM storage + superuser lockdown are required for strict immutability).

</details>

<details>
<summary><strong>8. Multi-Agent LangGraph Pipeline, Native FastAPI SSE &amp; React 19 Cockpit</strong> — <em>Shell &amp; Contracts Live / Graph Planned</em></summary>

```mermaid
sequenceDiagram
    autonumber
    actor User as BI Persona
    participant UI as React 19 Cockpit
    participant API as FastAPI 0.135+ Gateway
    participant Graph as LangGraph StateGraph
    participant Guard as Governance & FinOps
    participant DB as Postgres 18 RLS Reader
    participant Audit as audit.query_ledger

    User->>UI: Ask BI question (Persona + Region context)
    UI->>API: POST /api/v1/chat/stream (fetch ReadableStream)
    API->>Graph: graph.astream (messages, updates, custom)
    Graph->>Guard: 1. Intent + 4-Tag RedisVL Cache Check
    alt Cache Miss
        Graph->>Guard: 2. Hybrid RRF Schema Pruner (Top-8)
        Graph->>Graph: 3. NL2SQL Compiler (json_schema strict=True)
        Graph->>Guard: 4. SQLGlot Firewall + EXPLAIN FinOps Rewrite
        Graph-->>UI: SSE stage_update + sql_diff
        Graph->>DB: 5. Verified SET LOCAL tx (max 2 self-heal retries)
        DB-->>Graph: Region-isolated rows
        Graph->>Graph: 6. ChartSpec + Executive Narrative
        Graph->>Audit: 7. Advisory-locked HMAC append + Cache Store
    end
    API-->>UI: SSE data_rows + chart_spec + token + audit_receipt + done
```

- **Seven-Node `StateGraph`**: (1) Intent & RBAC Semantic Cache -> (2) Hybrid Schema & Metric Pruner -> (3) NL2SQL & Semantic Compiler -> (4) Security Firewall & FinOps Optimizer -> (5) RLS Execution & Bounded Self-Healing (max 2 retries) -> (6) `ChartSpec` & Executive Narrative (`line`, `bar`, `stacked_bar`, `scatter`, `table`, `kpi_card`) -> (7) Cryptographic Audit & Cache Write.
- **Typed SSE Contract & Client**: All 8 event variants (`stage_update`, `sql_diff`, `data_rows`, `chart_spec`, `token`, `audit_receipt`, `error`, `done`) are strictly typed in [`frontend/src/types/sse.ts`](./frontend/src/types/sse.ts) and parsed via `eventsource-parser` (`createParser`, ignoring `: ping` keep-alives).
- **Executive Cockpit Controls**: Pairs [`<EChartRenderer />`](./frontend/src/components/charts/EChartRenderer.tsx) (`ResizeObserver`-managed Apache ECharts 6) with a top **Persona/RLS Switcher**, **SQL & FinOps Diff Drawer**, **CertyFAST Lineage Inspector**, **Proactive Anomaly Feed**, and one-click **Audit Chain Verifier**.

</details>

<details>
<summary><strong>9. Observability, 40-Case Golden Eval &amp; LoadFAST CI Gate</strong> — <em>OTel Bootstrap Live / Suites Planned</em></summary>

- **Azure Monitor OpenTelemetry**: [`backend/app/main.py`](./backend/app/main.py) calls `configure_azure_monitor(logger_name="sentinelbi")` **prior** to `import fastapi` whenever `APPLICATIONINSIGHTS_CONNECTION_STRING` is present so ASGI HTTP route instrumentation attaches reliably without duplicate log ingestion (and leverages `1.8.8+` GenAI agent attribution processors).
- **Golden NL2SQL & Azure AI Evaluation Gate** ([`run-nl2sql-eval`](./.agents/skills/run-nl2sql-eval/SKILL.md)): Evaluates 30 analytical SQL benchmarks + 10 adversarial SQLi/PII/RLS bypass prompts enforcing:
  - **100%** adversarial security block rate (`10/10`)
  - **&ge; 85%** Execution Accuracy (EX, `1e-2` float tolerance)
  - **&ge; 95%** Hybrid Schema Retriever `Recall@8`
  - **&ge; 4.0 / 5.0** `GroundednessEvaluator` & `RelevanceEvaluator` via `azure-ai-evaluation`
- **LoadFAST Headless Locust Gate** ([`run-loadfast-ci`](./.agents/skills/run-loadfast-ci/SKILL.md)): Simulates 50 concurrent BI users (`-u 50 -r 10 --run-time 60s`), failing CI if error rate exceeds **1%**, cached p95 exceeds **250 ms**, or live analytical SQL p95 exceeds **2,500 ms**.

</details>

---

## Quick Start

### Prerequisites

- **Python**: `3.12+` with [`uv`](https://docs.astral.sh/uv/)
- **Node.js**: `22+` with `npm`
- **Containers**: Docker Engine / Docker Desktop with `docker compose`

### 1. Configure Environment Variables

Copy the template and set strong local credentials (never commit `.env`):

```bash
# macOS / Linux (Bash)
cp .env.example .env

# Windows (PowerShell)
Copy-Item .env.example .env
```

Update `POSTGRES_PASSWORD`, `DATABASE_URL`, `DATABASE_URL_SYNC_COMPAT`, `DATABASE_URI`, and `AUDIT_HMAC_SECRET` in `.env` (keep the `sentinel_app` and `sentinel_reader` passwords consistent across the three connection URLs before running `alembic upgrade head`, as the initial migration provisions those database roles using the configured URL credentials). Set `LLM_PROVIDER` (`gemini`, `groq`, or `azure`) along with its corresponding API key or `AZURE_AI_PROJECT_ENDPOINT` when running LLM-backed workflows, and `EMBEDDING_PROVIDER` (`auto`, `azure`, `gemini`, or `local`) to choose the semantic catalog embedder.

### 2. Start PostgreSQL 18 (`pgvector`) & Redis 8

```bash
# Core stack: PostgreSQL 18 + pgvector (:5432) and Redis 8 (:6379)
docker compose up -d

# Optional Lakehouse REST profile (+ MinIO on :9000/:9001 and iceberg-rest on :8181)
docker compose --profile lakehouse up -d

docker compose ps
```

### 3. Install Dependencies, Migrate, Seed & Sync Iceberg

```bash
# Backend dependencies (locked reproducible environment)
cd backend
uv sync --locked

# Apply the star schema, 24 monthly partitions, FORCE RLS policies, and audit triggers
uv run alembic upgrade head

# Seed 500,050 sales rows, 864,000 inventory snapshots, 25k customers & 3 anomalies
uv run python -m app.db.seed --seed 42

# Validate the semantic layer (CertyFAST) and index the hybrid retrieval catalog
uv run python -m app.semantic.linter --live-db
uv run python -m app.semantic.indexer

# Export partitioned Parquet into PyIceberg SQLite catalog & verify DuckDB 2.0 parity
uv run python -m app.lakehouse.sync_iceberg
```

```bash
# Frontend dependencies
cd ../frontend
npm ci
```

### 4. Launch Local Development Servers

```bash
# Terminal 1 — FastAPI backend (:8000)
cd backend
uv run uvicorn app.main:app --reload --port 8000

# Terminal 2 — React 19 Vite cockpit (:5173, proxies /api and /health -> :8000)
cd frontend
npm run dev
```

Visit **`http://localhost:5173`** for the executive cockpit preview, **`http://localhost:8000/health`** for the liveness probe, and **`http://localhost:8000/docs`** for the interactive API reference (including `/api/v1/semantic/lint`, `/lineage`, and `/export`).

> **Note**: Re-run `uv run python -m app.semantic.indexer` whenever you change `EMBEDDING_PROVIDER` so stored catalog vectors match the runtime query embedder.

---

## Verification and Testing

All checks below run cleanly against the live repository and local Docker stack:

```bash
# 1. Audit the 6-primitive Antigravity control plane
node .agents/skills/env-setup/scripts/verify-setup.mjs

# 2. Backend static analysis, strict typing & full test suite (Unit + Integration + FORCE RLS Security)
cd backend
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest -v

# 3. Semantic governance scorecard against the live catalog (expects 100/100)
uv run python -m app.semantic.linter --live-db

# 4. Frontend strict TypeScript, ESLint & production build
cd ../frontend
npm run typecheck
npm run lint
npm run build
```

<details>
<summary><strong>Verified Local Suite Coverage (44/44 Backend Tests Passing)</strong></summary>

- **Unit (`backend/tests/unit/`)**:
  - `test_health.py` (5 tests): `/health` response & `x-request-id` generation, unsafe header sanitization, `GEMINI_API_KEY`/`GOOGLE_API_KEY` & `DATABASE_URL_SYNC_COMPAT` settings resolution, non-dev placeholder/weak-HMAC rejection, and verification that `azure-ai-inference`, `sse-starlette`, and `sqlglot[rs]` are absent.
  - `test_audit_ledger.py` (4 tests): Deterministic canonical UTF-8 payload & metadata key-order invariance, pipe-delimiter rejection in header fields, single-character SQL tamper detection, and empty-secret rejection.
  - `test_semantic_linter.py` (12 tests): 100/100 CertyFAST score on the repository YAML, targeted mutations proving each of the 5 categories (schema drift, join fan-out & chasm traps, unused/undocumented & PII fields, `NULLIF` guards & legacy keys, lineage), JSON/Markdown export, and metric-expression injection blocking (multi-statement, subquery, `pg_sleep`, `pg_read_file`).
  - `test_semantic_retriever.py` (9 tests): Lexical query preparation for identifiers, code prefixes & paraphrases, exact RRF `k = 60` and Recall@K math, deterministic 1536-dim embedding normalization & semantic alignment, mocked Gemini/Azure providers, and retriever input validation & SQL parameter binding.
  - `test_semantic_api.py` (4 tests): `/api/v1/semantic/lint`, `/lineage` (full, filtered, `404`, `422`), `/export` (Markdown & JSON), and sanitized `503` responses that never leak connection strings.
- **Integration (`backend/tests/integration/`)**:
  - `test_semantic_hybrid_retrieval.py` (3 tests): Live CertyFAST 100/100 with all 10 compiled metrics executing under `FORCE RLS`, `EXPLAIN` confirmation of HNSW + dual GIN index usage, **Recall@8 &ge; 95%** across exact-identifier and executive-paraphrase suites, and the three semantic API endpoints against live PostgreSQL 18.
  - `test_warehouse_rls_audit_iceberg.py` (2 tests): Live PostgreSQL 18 verification of 24 `fact_sales_2025_01`..`2026_12` partitions, exact row counts (`500,050` sales, `864,000` inventory, `4` regions, `48` stores, `500` SKUs, `25,000` customers, `3` anomalies), `HNSW` + `'english'`/`'simple'` `GIN` indexes, and DuckDB 2.0 `iceberg_scan` exact `500,050` row parity.
- **Security (`backend/tests/security/`)**:
  - `test_rls_and_audit_ledger.py` (5 tests): `sentinel_reader` privilege hardening (`NOBYPASSRLS`, `default_transaction_read_only=on`, `force_custom_plan`, `8000ms` timeout), `FORCE RLS` fail-closed `0`-row behavior & direct partition access denial, concurrent `Global_VP`/`APAC_Manager` pooled connection isolation without cross-region leakage, database rejection of `UPDATE`/`DELETE`/`TRUNCATE` on `audit.query_ledger`, and concurrent advisory-locked append + tamper detection.

</details>

---

## Antigravity Control Plane

SentinelBI is natively wired for **Google Antigravity** (**App**, **IDE**, and **`agy` CLI**) operating inside the OS-level **Terminal Sandbox** (`Proceed in Sandbox` / `auto` mode) across six modular primitives:

| Primitive | Location | Purpose |
| :--- | :--- | :--- |
| **Root Constitution** | [`AGENTS.md`](./AGENTS.md) | Locks the 2026 stack invariants, async backend policy, TDD workflow, and 4 HITL artifacts (Implementation Plans, Code Diffs, Eval/Load Logs, Browser QA Recordings) |
| **Flat Modular Rules** | [`.agents/rules/*.md`](./.agents/rules) | 12 single-level rules (`00-*` through `99-*` + domain invariants for Python, PostgreSQL `FORCE RLS`, SQLGlot, and React/ECharts) |
| **Lazy Read-Only MCPs** | [`.agents/mcp_config.json`](./.agents/mcp_config.json) | On-demand tool schemas for `postgres-sentinel-ro` (`--access-mode=restricted`), `azure-readonly` (`--read-only`), `context7-docs`, and `github-readonly` |
| **Progressive Skills** | [`.agents/skills/*/SKILL.md`](./.agents/skills) | 11 operational playbooks (`env-setup`, `plan-milestone`, `postgres-bi-exploration`, `bootstrap-sentinelbi`, `seed-retail-warehouse`, `verify-rls-and-audit`, `run-nl2sql-eval`, `run-loadfast-ci`, `eval-and-load-harness`, `browser-qa-verification`, `parallel-worktree-delivery`) |
| **Subagents & Workflows** | [`.agents/agents/*.md`](./.agents/agents) · [`.agents/workflows/*.py`](./.agents/workflows) | 9 specialized agents (`bi-architect`, `sql-data-engineer`, `finops-sql-optimizer`, `frontend-ui-builder`, `frontend-viz-builder`, `qa-browser-verifier`, `eval-load-runner`, `security-diff-reviewer`, `security-rls-auditor`) + isolated Git worktree `/run-workflow` pipelines |
| **Lifecycle Hooks** | [`.agents/hooks.json`](./.agents/hooks.json) | Synchronous `PreToolUse` safety guard ([`pre_tool_guard.py`](./.agents/scripts/pre_tool_guard.py)) and `PostToolUse` auto-lint/formatters ([`post_edit_lint.py`](./.agents/scripts/post_edit_lint.py)) |

---

## Repository Structure

```text
SentinelBI/
├── AGENTS.md                                  # Workspace constitution & 2026 stack invariants
├── LICENSE                                    # MIT License
├── docker-compose.yml                         # Postgres 18 (pgvector), Redis 8 & optional MinIO + iceberg-rest
├── .env.example                               # Sanitized environment variable template
├── .github/workflows/ci.yml                   # Control-plane, compose, backend & frontend CI gates
├── .agents/
│   ├── agents/                                # 9 domain specialist subagents
│   ├── rules/                                 # 12 flat Antigravity governance rules
│   ├── skills/                                # 11 progressive playbooks + setup verifier
│   ├── workflows/                             # /run-workflow parallel worktree & gate scripts
│   ├── scripts/                               # PreToolUse safety guard & PostToolUse formatter
│   ├── hooks.json                             # Lifecycle hook wiring
│   └── mcp_config.json                        # Lazy read-only MCP bridges
├── backend/
│   ├── pyproject.toml                         # uv project manifest, Ruff & strict Mypy config
│   ├── alembic/versions/                      # Initial warehouse migration (24 partitions, RLS, audit)
│   ├── app/
│   │   ├── main.py                            # OTel-ordered FastAPI >=0.135.0 entrypoint & /health
│   │   ├── core/config.py                     # Typed Settings rejecting placeholders outside dev
│   │   ├── db/                                # SQLAlchemy 2.x models, pool-safe RLS helper, seed=42 generator
│   │   ├── audit/                             # Canonical HMAC-SHA256 ledger writer & chain verifier
│   │   ├── lakehouse/                         # PyIceberg SQLite exporter & DuckDB 2.0 parity verifier
│   │   ├── semantic/                          # MetricFlow loader & compiler, CertyFAST linter, embeddings, indexer & RRF retriever
│   │   ├── api/                               # Semantic governance API (lint, lineage, export); chat SSE & audit verify planned
│   │   ├── governance/                        # (scaffolded) SQLGlot[c] AST firewall, PII guard & RedisVL cache
│   │   ├── finops/                            # (scaffolded) EXPLAIN JSON cost model, SARGable rewriter & Z-score worker
│   │   └── agents/                            # (scaffolded) LangGraph StateGraph & AsyncPostgresSaver nodes
│   └── tests/
│       ├── unit/                              # Health, HMAC, CertyFAST, retriever & semantic API unit tests
│       ├── integration/                       # Live Postgres 18 partitions, Iceberg parity, metrics & Recall@8 gate
│       ├── security/                          # Adversarial FORCE RLS, pool isolation & audit trigger tests
│       ├── evals/                             # (planned) 40-case golden EX & Azure AI Evaluation suite
│       └── load/                              # (planned) LoadFAST headless Locust benchmark
├── frontend/
│   ├── package.json                             # React 19, Vite 6, Tailwind v4, ECharts 6, eventsource-parser
│   └── src/
│       ├── App.tsx                              # Executive Cockpit scaffold & inspectable answer tabs
│       ├── components/charts/EChartRenderer.tsx # ResizeObserver-managed Apache ECharts component
│       ├── components/ui/                       # shadcn/ui Radix primitives (badge, button, card, tabs)
│       └── types/sse.ts                         # Discriminated union contracts for all 8 SSE events
├── semantic/                                  # dbt MetricFlow v1.12+ YAML (8 models, 10 governed metrics)
├── infra/                                     # (planned) Azure Bicep IaC modules
└── lakehouse/                                 # Local PyIceberg SQLite catalog & partitioned Parquet data
```

---

## Security & Governance Notes

- **Synthetic Data Only**: All 25,000 customer identities (`custXXXXXX@synthetic-retail.test`), phone numbers, store footprints, and transaction metrics generated by `--seed 42` are completely synthetic.
- **Credential Hygiene**: Never commit `.env`, `*.pem`, `*.key`, or real `AUDIT_HMAC_SECRET` / database credentials. Production and staging environments fail fast on startup if `CHANGE_ME` placeholders or weak HMAC secrets (`< 32` characters) are present.
- **Audit Immutability Scope**: `audit.query_ledger` is cryptographically **append-only and tamper-evident** at the database role and trigger layers; full WORM immutability in cloud production pairs this ledger with superuser lockdown and periodic head-hash anchoring to immutable Azure Blob Storage.

---

## License

This project is licensed under the **MIT License** — see the [LICENSE](./LICENSE) file for full terms and conditions.
