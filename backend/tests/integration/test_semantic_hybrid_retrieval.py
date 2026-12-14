"""Live PostgreSQL 18 integration tests for CertyFAST, compiled metrics, and Hybrid RRF Recall@8."""

from __future__ import annotations

import math

from httpx import AsyncClient
from sqlalchemy import text

from app.core.config import get_settings
from app.db.session import create_app_engine, create_reader_engine, run_in_rls_transaction
from app.semantic.embeddings import DeterministicLocalEmbeddingProvider
from app.semantic.indexer import (
    build_catalog_documents,
    format_pgvector_literal,
    index_semantic_catalog,
)
from app.semantic.linter import CertyFastLinter
from app.semantic.loader import (
    compile_metric_sql,
    introspect_postgres_catalog,
    load_semantic_registry,
)
from app.semantic.retriever import (
    _HYBRID_RRF_SQL,
    HybridSemanticRetriever,
    compute_rrf_score,
    evaluate_recall_at_k,
    prepare_lexical_queries,
)

# 12 exact technical identifier queries (SKU-, gross_margin_pct, STR-, etc.)
_EXACT_IDENTIFIER_CASES: tuple[tuple[str, set[str]], ...] = (
    ("gross_margin_pct", {"gross_margin_pct"}),
    ("SKU-", {"dim_products.sku", "dim_products"}),
    ("SKU-0042", {"dim_products.sku", "dim_products"}),
    ("stockout_rate", {"stockout_rate"}),
    ("avg_order_value", {"avg_order_value"}),
    ("promo_discount_rate", {"promo_discount_rate"}),
    ("yoy_revenue_growth", {"yoy_revenue_growth"}),
    ("net_revenue", {"net_revenue"}),
    ("gross_margin_amt", {"gross_margin_amt"}),
    ("days_of_supply", {"fact_inventory.days_of_supply", "avg_days_of_supply"}),
    ("STR-APAC-01", {"dim_stores.store_code", "dim_stores"}),
    ("dim_customers loyalty_tier", {"dim_customers", "dim_customers.loyalty_tier"}),
)

# 12 paraphrased executive BI questions spanning all 10 governed metrics, dims, anomalies & PII
_EXECUTIVE_PARAPHRASE_CASES: tuple[tuple[str, set[str]], ...] = (
    (
        "How profitable were electronics in Asia last quarter?",
        {"gross_margin_pct", "dim_products", "dim_regions"},
    ),
    (
        "Which European stores are running out of stock right now?",
        {"stockout_rate", "fact_inventory", "dim_stores"},
    ),
    (
        "What is our average customer basket size across shopping channels?",
        {"avg_order_value", "fact_sales"},
    ),
    (
        "How heavily did promotional markdowns cut into top-line sales?",
        {"promo_discount_rate", "price_promo_history"},
    ),
    (
        "Show annual year-over-year sales growth trajectory",
        {"yoy_revenue_growth", "net_revenue"},
    ),
    (
        "Total top-line revenue after discounts by store format",
        {"net_revenue", "dim_stores"},
    ),
    (
        "Gross profit dollars earned across product categories",
        {"gross_margin_amt", "dim_products"},
    ),
    (
        "How many units did North America sell in November?",
        {"total_units_sold", "fact_sales", "dim_regions"},
    ),
    (
        "How many days of inventory coverage remain before replenishment?",
        {"avg_days_of_supply", "fact_inventory"},
    ),
    (
        "Average spend per active shopper by loyalty tier",
        {"revenue_per_customer", "dim_customers"},
    ),
    (
        "Are there any unusual margin drops or stockout spikes flagged recently?",
        {"anomaly_alerts"},
    ),
    (
        "Which shopper contact details are restricted under PII rules?",
        {"dim_customers"},
    ),
)


async def test_live_postgres_certyfast_and_compiled_metric_execution() -> None:
    """Verify CertyFAST scores 100/100 on live Postgres 18 and all 10 metrics execute cleanly."""
    settings = get_settings()
    registry, loader_findings = load_semantic_registry(settings.semantic_dir)
    assert loader_findings == []

    reader_engine = create_reader_engine(settings)
    try:
        warehouse = await introspect_postgres_catalog(reader_engine)
        # Verify pg_catalog.pg_constraint surfaced all 12 foreign keys under sentinel_reader
        assert len(warehouse.foreign_keys) == 12
        assert len(warehouse.tables) == 8

        report = CertyFastLinter().lint(registry, warehouse, loader_findings=loader_findings)
        assert report.passed is True
        assert report.health_score == 100
        assert report.error_count == 0
        assert report.warning_count == 0
        assert report.governed_metric_count == 10

        # Execute every compiled governed metric SQL under sentinel_reader + FORCE RLS
        results: dict[str, float] = {}
        for metric_name in registry.governed_metrics:
            compiled_sql = compile_metric_sql(metric_name, registry)

            async def _run_metric(
                conn: object, sql_str: str = compiled_sql, m_name: str = metric_name
            ) -> float:
                # Narrow type at runtime via SQLAlchemy AsyncConnection interface
                res = await conn.execute(text(sql_str))  # type: ignore[attr-defined]
                rows = res.mappings().all()
                assert len(rows) >= 1
                non_null = [float(r[m_name]) for r in rows if r[m_name] is not None]
                assert len(non_null) >= 1, f"Metric '{m_name}' returned only NULL values"
                return non_null[-1]

            results[metric_name] = await run_in_rls_transaction(
                reader_engine,
                "APAC,EMEA,NA,LATAM",
                _run_metric,
            )

        assert results["net_revenue"] > 0.0
        assert results["gross_margin_amt"] > 0.0
        assert 10.0 < results["gross_margin_pct"] < 80.0
        assert 0.5 < results["stockout_rate"] < 25.0
        assert results["avg_order_value"] > 20.0
        assert 1.0 < results["promo_discount_rate"] < 30.0
        assert results["total_units_sold"] > 500_000.0
        assert results["avg_days_of_supply"] > 5.0
        assert results["revenue_per_customer"] > 100.0
        assert math.isfinite(results["yoy_revenue_growth"])
    finally:
        await reader_engine.dispose()


async def test_live_hybrid_rrf_index_plans_and_recall_at_8_gate() -> None:
    """Index live Postgres 18 catalog, verify HNSW/GIN plans, and prove Recall@8 >= 95%."""
    settings = get_settings()
    registry, loader_findings = load_semantic_registry(settings.semantic_dir)
    provider = DeterministicLocalEmbeddingProvider()

    app_engine = create_app_engine(settings)
    reader_engine = create_reader_engine(settings)
    try:
        warehouse = await introspect_postgres_catalog(reader_engine)
        report = CertyFastLinter().lint(registry, warehouse, loader_findings=loader_findings)
        docs = build_catalog_documents(registry, report)

        indexed = await index_semantic_catalog(app_engine, provider, docs)
        assert indexed == len(docs)

        # Verify HNSW + english GIN + simple GIN index scan compatibility via EXPLAIN
        q_vec = format_pgvector_literal(await provider.embed_query("gross_margin_pct"))
        en_q, si_q = prepare_lexical_queries("gross_margin_pct")
        async with reader_engine.connect() as conn:
            async with conn.begin():
                await conn.execute(text("SET LOCAL enable_seqscan = off"))
                plan_lines = (
                    (
                        await conn.execute(
                            text("EXPLAIN " + str(_HYBRID_RRF_SQL)),
                            {
                                "query_embedding": q_vec,
                                "en_query": en_q,
                                "simple_query": si_q,
                                "candidate_limit": 25,
                                "rrf_k": 60,
                                "top_k": 8,
                            },
                        )
                    )
                    .scalars()
                    .all()
                )
        plan_blob = "\n".join(plan_lines)
        assert "ix_semantic_catalog_embedding_hnsw" in plan_blob
        assert "ix_semantic_catalog_search_en_gin" in plan_blob
        assert "ix_semantic_catalog_search_simple_gin" in plan_blob

        retriever = HybridSemanticRetriever(reader_engine, provider)

        # 1. Exact technical identifier suite (12 queries)
        exact_expected: list[set[str]] = []
        exact_retrieved: list[list[str]] = []
        for query, expected_names in _EXACT_IDENTIFIER_CASES:
            res = await retriever.retrieve(query, top_k=8)
            assert len(res.hits) == 8
            for hit in res.hits:
                expected_rrf = compute_rrf_score(
                    hit.rank_vector,
                    hit.rank_english,
                    hit.rank_simple,
                    rrf_k=60,
                )
                assert math.isclose(hit.rrf_score, expected_rrf, abs_tol=1e-9)
            exact_expected.append(expected_names)
            exact_retrieved.append([h.object_name for h in res.hits])

        exact_recall = evaluate_recall_at_k(exact_expected, exact_retrieved, k=8)

        # 2. Paraphrased executive questions suite (12 queries)
        exec_expected: list[set[str]] = []
        exec_retrieved: list[list[str]] = []
        for query, expected_names in _EXECUTIVE_PARAPHRASE_CASES:
            res = await retriever.retrieve(query, top_k=8)
            assert len(res.hits) == 8
            exec_expected.append(expected_names)
            exec_retrieved.append([h.object_name for h in res.hits])

        exec_recall = evaluate_recall_at_k(exec_expected, exec_retrieved, k=8)

        overall_recall = evaluate_recall_at_k(
            [*exact_expected, *exec_expected],
            [*exact_retrieved, *exec_retrieved],
            k=8,
        )

        assert exact_recall >= 0.95, f"Exact identifier Recall@8={exact_recall:.4f} < 0.95"
        assert exec_recall >= 0.95, f"Executive paraphrase Recall@8={exec_recall:.4f} < 0.95"
        assert overall_recall >= 0.95, f"Overall Recall@8={overall_recall:.4f} < 0.95"

        # 3. Filtered retrieval returns only requested object_types
        metric_only = await retriever.retrieve(
            "gross_margin_pct",
            top_k=5,
            object_types=["metric"],
        )
        assert len(metric_only.hits) == 5
        assert all(h.object_type == "metric" for h in metric_only.hits)
        assert metric_only.hits[0].object_name == "gross_margin_pct"
    finally:
        await app_engine.dispose()
        await reader_engine.dispose()


async def test_live_semantic_api_exit_gate_endpoints(async_client: AsyncClient) -> None:
    """Verify /api/v1/semantic/lint, /lineage, and /export pass cleanly against live Postgres 18."""
    lint_resp = await async_client.get("/api/v1/semantic/lint", params={"live_db": "true"})
    assert lint_resp.status_code == 200
    lint_body = lint_resp.json()
    assert lint_body["passed"] is True
    assert lint_body["health_score"] == 100
    assert lint_body["error_count"] == 0
    assert lint_body["governed_metric_count"] == 10

    lineage_resp = await async_client.get(
        "/api/v1/semantic/lineage",
        params={"live_db": "true", "metric": "yoy_revenue_growth"},
    )
    assert lineage_resp.status_code == 200
    lineage_body = lineage_resp.json()
    assert set(lineage_body["metrics"]["yoy_revenue_growth"]["upstream_columns"]) == {
        "fact_sales.net_revenue",
        "fact_sales.sale_date",
    }

    export_md = await async_client.get(
        "/api/v1/semantic/export",
        params={"live_db": "true", "format": "markdown"},
    )
    assert export_md.status_code == 200
    assert "100 / 100" in export_md.text
    assert "```mermaid\nflowchart LR" in export_md.text

    export_json = await async_client.get(
        "/api/v1/semantic/export",
        params={"live_db": "true", "format": "json"},
    )
    assert export_json.status_code == 200
    assert export_json.json()["health_score"] == 100
