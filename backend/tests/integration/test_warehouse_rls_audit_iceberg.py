"""Integration tests for Phase 1 warehouse counts, partitions, indexes, and Iceberg parity."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from app.db.session import create_admin_engine
from app.lakehouse.sync_iceberg import query_iceberg_row_count


async def test_warehouse_partitions_row_counts_and_indexes() -> None:
    """Verify 24 monthly partitions, 500,050 sales, 864,000 inventory, 3 anomalies, and indexes."""
    settings = get_settings()
    engine: AsyncEngine = create_admin_engine(settings)
    try:
        async with engine.connect() as conn:
            partition_count = await conn.scalar(
                text(
                    """
                    SELECT COUNT(*)
                    FROM pg_inherits i
                    JOIN pg_class parent ON parent.oid = i.inhparent
                    JOIN pg_class child ON child.oid = i.inhrelid
                    WHERE parent.relname = 'fact_sales'
                      AND child.relname ~ '^fact_sales_202[56]_(0[1-9]|1[0-2])$'
                    """
                )
            )
            assert partition_count == 24

            sales_count = await conn.scalar(text("SELECT COUNT(*) FROM fact_sales"))
            assert sales_count == 500_050

            inventory_count = await conn.scalar(text("SELECT COUNT(*) FROM fact_inventory"))
            assert inventory_count == 864_000

            regions_count = await conn.scalar(text("SELECT COUNT(*) FROM dim_regions"))
            stores_count = await conn.scalar(text("SELECT COUNT(*) FROM dim_stores"))
            products_count = await conn.scalar(text("SELECT COUNT(*) FROM dim_products"))
            customers_count = await conn.scalar(text("SELECT COUNT(*) FROM dim_customers"))
            anomalies_count = await conn.scalar(text("SELECT COUNT(*) FROM anomaly_alerts"))

            assert regions_count == 4
            assert stores_count == 48
            assert products_count == 500
            assert customers_count == 25_000
            assert anomalies_count == 3

            index_names = (
                await conn.scalars(
                    text(
                        """
                        SELECT indexname
                        FROM pg_indexes
                        WHERE schemaname = 'public'
                          AND tablename = 'semantic_catalog_embeddings'
                        """
                    )
                )
            ).all()
            idx_blob = " ".join(index_names).lower()
            assert "hnsw" in idx_blob
            assert "en" in idx_blob
            assert "simple" in idx_blob
    finally:
        await engine.dispose()


def test_duckdb_iceberg_scan_matches_postgres_fact_sales_count() -> None:
    """Verify DuckDB 2.0 iceberg_scan returns exact 500,050 row parity with Postgres."""
    settings = get_settings()
    iceberg_count = query_iceberg_row_count(settings.lakehouse_dir)
    assert iceberg_count == 500_050
