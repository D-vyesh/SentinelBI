"""Semantic catalog document builder and PostgreSQL pgvector/tsvector indexer.

Purpose:
    Converts governed semantic models, KPIs, curated columns, and verified SQL exemplars
    into indexable documents and upserts their 1536-dim embeddings into PostgreSQL.

Responsibilities:
    - Validates and serializes finite float vectors into pgvector `[...]` literals.
    - Builds non-redundant `CatalogDocument` entries enriched with lineage SQL and synonyms.
    - Atomically upserts active documents and prunes stale rows inside one transaction.
    - Enforces CertyFAST pass gate before indexing via the CLI entrypoint.

Dependencies:
    - `sqlalchemy.ext.asyncio.AsyncEngine`, `app.semantic.embeddings`, `app.semantic.linter`,
      `app.semantic.loader`, and `app.semantic.models`.

Integration:
    Executed via CLI (`python -m app.semantic.indexer`) and covered by semantic
    unit and live hybrid-retrieval integration tests.
"""

from __future__ import annotations

import argparse
import asyncio
import math
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from app.db.session import create_app_engine, create_reader_engine
from app.semantic.embeddings import (
    EMBEDDING_DIMENSIONS,
    EmbeddingProvider,
    create_embedding_provider,
)
from app.semantic.linter import CertyFastLinter
from app.semantic.loader import (
    build_catalog_from_sqlalchemy,
    introspect_postgres_catalog,
    load_semantic_registry,
)
from app.semantic.models import CatalogDocument, GovernanceReport, SemanticRegistry

_VERIFIED_SQL_EXEMPLARS: tuple[CatalogDocument, ...] = (
    CatalogDocument(
        doc_id="exemplar:regional_category_margin",
        object_type="exemplar",
        object_name="regional_category_margin_profitability",
        description=(
            "Verified analytical pattern calculating gross_margin_pct and gross_margin_amt "
            "by operating region (APAC, EMEA, NA, LATAM) and product category using a SARGable "
            "half-open sale_date interval."
        ),
        synonyms=(
            "regional profitability electronics Asia margin by category quarterly profit margin "
            "gross_margin_pct dim_products dim_regions"
        ),
        ddl_context=(
            "SELECT r.region_code, p.category, "
            "SUM(s.gross_margin) AS gross_margin_amt, "
            "CAST(SUM(s.gross_margin) AS NUMERIC) "
            "/ NULLIF(SUM(s.net_revenue), 0) * 100.0 AS gross_margin_pct "
            "FROM fact_sales s "
            "JOIN dim_products p ON p.product_id = s.product_id "
            "JOIN dim_regions r ON r.region_code = s.region_code "
            "WHERE s.sale_date >= DATE '2026-10-01' AND s.sale_date < DATE '2027-01-01' "
            "GROUP BY r.region_code, p.category ORDER BY gross_margin_pct ASC LIMIT 100"
        ),
    ),
    CatalogDocument(
        doc_id="exemplar:emea_stockout_stores",
        object_type="exemplar",
        object_name="store_stockout_rate_diagnostics",
        description=(
            "Verified analytical pattern computing store-level stockout_rate across "
            "fact_inventory joined with dim_stores and dim_regions to spot stockouts."
        ),
        synonyms=(
            "EMEA stockout stores running out of stock shelf availability shortage "
            "stockout_rate fact_inventory dim_stores"
        ),
        ddl_context=(
            "SELECT st.store_code, st.store_name, st.city, "
            "CAST(SUM(CASE WHEN i.stockout_flag THEN 1 ELSE 0 END) AS NUMERIC) "
            "/ NULLIF(COUNT(i.inventory_id), 0) * 100.0 AS stockout_rate "
            "FROM fact_inventory i JOIN dim_stores st ON st.store_id = i.store_id "
            "WHERE i.region_code = 'EMEA' "
            "GROUP BY st.store_code, st.store_name, st.city ORDER BY stockout_rate DESC LIMIT 50"
        ),
    ),
    CatalogDocument(
        doc_id="exemplar:channel_aov_basket",
        object_type="exemplar",
        object_name="channel_and_store_format_aov",
        description=(
            "Verified analytical pattern computing avg_order_value (average customer basket size) "
            "and net_revenue across sales channels and retail store formats."
        ),
        synonyms=(
            "average basket size AOV avg_order_value channel store format checkout spend "
            "fact_sales dim_stores"
        ),
        ddl_context=(
            "SELECT s.channel, st.store_format, "
            "CAST(SUM(s.net_revenue) AS NUMERIC) "
            "/ NULLIF(COUNT(DISTINCT s.sale_id), 0) AS avg_order_value "
            "FROM fact_sales s JOIN dim_stores st ON st.store_id = s.store_id "
            "GROUP BY s.channel, st.store_format ORDER BY avg_order_value DESC LIMIT 50"
        ),
    ),
    CatalogDocument(
        doc_id="exemplar:promo_markdown_erosion",
        object_type="exemplar",
        object_name="promotional_markdown_discount_impact",
        description=(
            "Verified analytical pattern comparing promo_discount_rate against gross_margin_pct "
            "and scheduled campaigns in price_promo_history to measure markdown erosion."
        ),
        synonyms=(
            "promotional markdowns discount erosion promo_discount_rate price_promo_history "
            "PROMO- discount depth"
        ),
        ddl_context=(
            "SELECT s.region_code, "
            "CAST(SUM(s.discount_amount) AS NUMERIC) "
            "/ NULLIF(SUM(s.gross_revenue), 0) * 100.0 AS promo_discount_rate, "
            "CAST(SUM(s.gross_margin) AS NUMERIC) "
            "/ NULLIF(SUM(s.net_revenue), 0) * 100.0 AS gross_margin_pct "
            "FROM fact_sales s GROUP BY s.region_code ORDER BY promo_discount_rate DESC LIMIT 20"
        ),
    ),
    CatalogDocument(
        doc_id="exemplar:yoy_revenue_trajectory",
        object_type="exemplar",
        object_name="monthly_yoy_revenue_growth_trend",
        description=(
            "Verified analytical pattern computing monthly yoy_revenue_growth by comparing current "
            "year net_revenue against prior-year net_revenue with NULLIF division protection."
        ),
        synonyms=(
            "year over year revenue growth annual sales trajectory yoy_revenue_growth net_revenue "
            "prior year comparison"
        ),
        ddl_context=(
            "WITH monthly AS ("
            "SELECT CAST(DATE_TRUNC('month', sale_date) AS DATE) AS metric_period, "
            "SUM(net_revenue) AS net_revenue FROM fact_sales GROUP BY 1) "
            "SELECT c.metric_period, "
            "(c.net_revenue - p.net_revenue) "
            "/ NULLIF(p.net_revenue, 0) * 100.0 AS yoy_revenue_growth "
            "FROM monthly c LEFT JOIN monthly p "
            "ON p.metric_period = CAST(c.metric_period - INTERVAL '1 year' AS DATE) "
            "ORDER BY c.metric_period LIMIT 24"
        ),
    ),
    CatalogDocument(
        doc_id="exemplar:sku_sales_lookup",
        object_type="exemplar",
        object_name="sku_level_sales_and_margin_lookup",
        description=(
            "Verified analytical pattern filtering dim_products.sku (SKU-0001..SKU-0500) joined "
            "to fact_sales and fact_inventory for SKU performance, margin, and stockout lookup."
        ),
        synonyms=(
            "SKU- SKU-0042 SKU-0001 exact SKU lookup item code product performance "
            "dim_products.sku gross_margin_pct"
        ),
        ddl_context=(
            "SELECT p.sku, p.product_name, p.category, SUM(s.net_revenue) AS net_revenue, "
            "CAST(SUM(s.gross_margin) AS NUMERIC) "
            "/ NULLIF(SUM(s.net_revenue), 0) * 100.0 AS gross_margin_pct "
            "FROM fact_sales s JOIN dim_products p ON p.product_id = s.product_id "
            "WHERE p.sku LIKE 'SKU-%' GROUP BY p.sku, p.product_name, p.category LIMIT 50"
        ),
    ),
)


def format_pgvector_literal(vec: Sequence[float], expected_dim: int = EMBEDDING_DIMENSIONS) -> str:
    """Validate finite dimensionality and format a Python float sequence as a pgvector literal."""
    if len(vec) != expected_dim:
        raise ValueError(f"Expected vector of length {expected_dim}, received {len(vec)}")
    for val in vec:
        if not math.isfinite(val):
            raise ValueError("Vector contains non-finite float value (NaN or Inf)")
    return "[" + ",".join(f"{float(x):.8f}" for x in vec) + "]"


def build_catalog_documents(
    registry: SemanticRegistry,
    report: GovernanceReport,
) -> list[CatalogDocument]:
    """Build crisp, non-redundant catalog documents from the semantic registry and lineage DAG."""
    docs: list[CatalogDocument] = []

    # 1. Governed metrics (10 canonical KPIs)
    for metric_name, metric in registry.governed_metrics.items():
        lin = report.lineage_dag.metrics.get(metric_name)
        upstream_str = ", ".join(lin.upstream_columns) if lin else ""
        compiled_sql = lin.compiled_sql if lin else ""
        synonyms = " ".join(
            dict.fromkeys([metric.name, metric.label, *metric.config.meta.synonyms])
        )
        ddl_context = (
            f"METRIC {metric.name} ({metric.type}, unit={metric.config.meta.unit or 'scalar'})\n"
            f"Label: {metric.label}\n"
            f"Upstream Columns: {upstream_str}\n"
            f"Canonical SQL: {compiled_sql}"
        )
        docs.append(
            CatalogDocument(
                doc_id=f"metric:{metric_name}",
                object_type="metric",
                object_name=metric.name,
                description=f"{metric.label}: {metric.description}",
                synonyms=synonyms,
                ddl_context=ddl_context,
            )
        )

    # 2. Semantic models (8 retail star-schema & operational tables)
    for model_name, model in registry.models.items():
        meta = model.semantic_model.config.meta
        col_summaries: list[str] = []
        fk_summaries: list[str] = []
        pii_cols: list[str] = []
        for col in model.columns:
            tags: list[str] = []
            if col.entity:
                tags.append(f"entity:{col.entity.type}={col.entity.name}")
                if col.entity.type == "foreign":
                    fk_summaries.append(f"{col.name} -> {col.entity.name}")
            if col.dimension:
                tags.append(f"dim:{col.dimension.type}")
            if col.config.meta.pii:
                tags.append("PII_RESTRICTED")
                pii_cols.append(col.name)
            tag_str = f" [{', '.join(tags)}]" if tags else ""
            col_summaries.append(f"{col.name}{tag_str}")

        synonyms = " ".join(dict.fromkeys([model.name, *meta.synonyms]))
        ddl_lines = [
            f"TABLE {model.name} (role={meta.table_role})",
            f"RLS: {meta.rls_column or 'none'} | Partition Key: {meta.partition_key or 'none'}",
            f"Columns: {', '.join(col_summaries)}",
        ]
        if fk_summaries:
            ddl_lines.append(f"Foreign Entities: {', '.join(fk_summaries)}")
        if pii_cols:
            ddl_lines.append(
                f"PII Governance: {', '.join(pii_cols)} require pii_cleared=true (no metric agg)"
            )
        docs.append(
            CatalogDocument(
                doc_id=f"model:{model_name}",
                object_type="model",
                object_name=model.name,
                description=model.description,
                synonyms=synonyms,
                ddl_context="\n".join(ddl_lines),
            )
        )

        # 3. High-signal curated columns (`index_in_catalog: true`)
        for col in model.columns:
            if not col.config.meta.index_in_catalog:
                continue
            col_fqn = f"{model.name}.{col.name}"
            col_synonyms = " ".join(dict.fromkeys([col_fqn, col.name, *col.config.meta.synonyms]))
            role_parts: list[str] = []
            if col.entity:
                role_parts.append(f"entity={col.entity.type}:{col.entity.name}")
            if col.dimension:
                role_parts.append(f"dimension={col.dimension.type}")
            if col.granularity:
                role_parts.append(f"granularity={col.granularity}")
            if col.config.meta.pii:
                role_parts.append("PII=true (requires pii_cleared)")
            docs.append(
                CatalogDocument(
                    doc_id=f"column:{col_fqn}",
                    object_type="column",
                    object_name=col_fqn,
                    description=col.description,
                    synonyms=col_synonyms,
                    ddl_context=f"COLUMN {col_fqn} ({', '.join(role_parts) or 'attribute'})",
                )
            )

    # 4. Verified SQL exemplars
    docs.extend(_VERIFIED_SQL_EXEMPLARS)
    return docs


async def index_semantic_catalog(
    engine: AsyncEngine,
    provider: EmbeddingProvider,
    documents: Sequence[CatalogDocument],
    *,
    run_analyze: bool = False,
) -> int:
    """Embed and atomically upsert catalog documents into `semantic_catalog_embeddings`.

    Pass `run_analyze=True` only when connected as table owner/admin (PostgreSQL requires
    ownership or `MAINTAIN` privilege for `ANALYZE`).
    """
    if not documents:
        return 0

    texts_to_embed = [
        f"{doc.object_name} {doc.description} {doc.synonyms}".strip() for doc in documents
    ]
    vectors = await provider.embed_documents(texts_to_embed)
    if len(vectors) != len(documents):
        raise RuntimeError(
            f"Embedding provider returned {len(vectors)} vectors for {len(documents)} documents"
        )

    upsert_sql = text(
        """
        INSERT INTO semantic_catalog_embeddings (
            doc_id, object_type, object_name, description, synonyms, ddl_context, embedding
        )
        VALUES (
            :doc_id, :object_type, :object_name, :description, :synonyms, :ddl_context,
            CAST(:embedding AS vector(1536))
        )
        ON CONFLICT (doc_id) DO UPDATE SET
            object_type = EXCLUDED.object_type,
            object_name = EXCLUDED.object_name,
            description = EXCLUDED.description,
            synonyms = EXCLUDED.synonyms,
            ddl_context = EXCLUDED.ddl_context,
            embedding = EXCLUDED.embedding
        """
    )
    prune_sql = text(
        "DELETE FROM semantic_catalog_embeddings WHERE NOT (doc_id = ANY(:active_doc_ids))"
    )

    active_ids = [doc.doc_id for doc in documents]
    async with engine.begin() as conn:
        for doc, vec in zip(documents, vectors, strict=True):
            await conn.execute(
                upsert_sql,
                {
                    "doc_id": doc.doc_id,
                    "object_type": doc.object_type,
                    "object_name": doc.object_name,
                    "description": doc.description,
                    "synonyms": doc.synonyms,
                    "ddl_context": doc.ddl_context,
                    "embedding": format_pgvector_literal(vec, expected_dim=provider.dimensions),
                },
            )
        await conn.execute(prune_sql, {"active_doc_ids": active_ids})

    if run_analyze:
        async with engine.connect() as conn:
            autocommit_conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            await autocommit_conn.execute(text("ANALYZE semantic_catalog_embeddings"))

    return len(documents)


async def _run_cli(
    semantic_dir: Path,
    provider_override: str | None,
    *,
    offline_schema: bool = False,
) -> int:
    settings = get_settings()
    registry, loader_findings = load_semantic_registry(semantic_dir)

    if offline_schema:
        warehouse = build_catalog_from_sqlalchemy()
    else:
        reader_engine = create_reader_engine(settings)
        try:
            warehouse = await introspect_postgres_catalog(reader_engine)
        finally:
            await reader_engine.dispose()

    report = CertyFastLinter().lint(registry, warehouse, loader_findings=loader_findings)
    if not report.passed:
        raise RuntimeError(
            f"Refusing to index catalog: CertyFAST failed with {report.error_count} error(s)."
        )

    documents = build_catalog_documents(registry, report)
    provider = create_embedding_provider(settings, override=provider_override)
    app_engine = create_app_engine(settings)
    try:
        indexed_count = await index_semantic_catalog(app_engine, provider, documents)
    finally:
        await app_engine.dispose()

    print(
        f"Indexed {indexed_count} semantic catalog documents into semantic_catalog_embeddings "
        f"(provider={type(provider).__name__}, certyfast_score={report.health_score}/100)"
    )
    return 0


def main() -> None:
    """CLI entrypoint (`uv run python -m app.semantic.indexer`)."""
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Index SentinelBI semantic catalog embeddings.")
    parser.add_argument(
        "--semantic-dir",
        type=Path,
        default=settings.semantic_dir,
        help="Path to semantic YAML directory",
    )
    parser.add_argument(
        "--provider",
        choices=("auto", "azure", "gemini", "local"),
        default=None,
        help="Optional override for embedding provider",
    )
    parser.add_argument(
        "--offline-schema",
        action="store_true",
        help="Validate semantic YAML against SQLAlchemy ORM metadata instead of live Postgres",
    )
    args = parser.parse_args()
    raise SystemExit(
        asyncio.run(_run_cli(args.semantic_dir, args.provider, offline_schema=args.offline_schema))
    )


if __name__ == "__main__":
    main()
