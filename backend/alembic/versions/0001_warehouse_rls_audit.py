"""Retail star schema, 24 monthly partitions, FORCE RLS, and audit ledger.

Purpose:
    Creates the SentinelBI PostgreSQL 18 warehouse schema, hardened database roles,
    24 declarative monthly partitions on `fact_sales`, fail-closed FORCE RLS policies,
    pgvector HNSW + dual tsvector GIN indexes, and the append-only `audit.query_ledger`.

Revision ID: 0001_phase1_warehouse
Revises:
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from sqlalchemy.engine import make_url

from alembic import op
from app.core.config import get_settings

revision: str = "0001_phase1_warehouse"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RLS_TABLES = (
    "dim_stores",
    "dim_customers",
    "price_promo_history",
    "fact_sales",
    "fact_inventory",
    "anomaly_alerts",
)


def _role_passwords() -> tuple[str, str]:
    settings = get_settings()
    app_pw = (
        settings.sentinel_app_password
        or make_url(settings.database_url).password
        or make_url(settings.database_url_sync_compatible).password
        or "CHANGE_ME"
    )
    reader_pw = (
        settings.sentinel_reader_password or make_url(settings.database_uri).password or "CHANGE_ME"
    )
    if settings.environment != "development" and (
        not app_pw or app_pw == "CHANGE_ME" or not reader_pw or reader_pw == "CHANGE_ME"
    ):
        raise RuntimeError(
            "Non-development environments require non-placeholder role passwords for "
            "sentinel_app and sentinel_reader."
        )
    return app_pw, reader_pw


def _partition_bounds() -> list[tuple[str, str, str]]:
    bounds: list[tuple[str, str, str]] = []
    for year in (2025, 2026):
        for month in range(1, 13):
            start = date(year, month, 1)
            end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
            bounds.append(
                (
                    f"fact_sales_{year}_{month:02d}",
                    start.isoformat(),
                    end.isoformat(),
                )
            )
    return bounds


def upgrade() -> None:
    app_pw, reader_pw = _role_passwords()

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # 1. Roles: audit_owner (NOLOGIN), sentinel_app, sentinel_reader
    conn = op.get_bind()
    conn.exec_driver_sql(
        "SELECT set_config('sentinelbi.app_pw', %s, true), "
        "set_config('sentinelbi.reader_pw', %s, true)",
        (app_pw, reader_pw),
    )
    op.execute(
        """
        DO $$
        DECLARE
            v_app_pw text := current_setting('sentinelbi.app_pw', true);
            v_reader_pw text := current_setting('sentinelbi.reader_pw', true);
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'audit_owner') THEN
                CREATE ROLE audit_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sentinel_app') THEN
                EXECUTE format(
                    'CREATE ROLE sentinel_app WITH LOGIN NOSUPERUSER '
                    'NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L',
                    v_app_pw
                );
            ELSE
                EXECUTE format(
                    'ALTER ROLE sentinel_app WITH LOGIN NOSUPERUSER '
                    'NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L',
                    v_app_pw
                );
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sentinel_reader') THEN
                EXECUTE format(
                    'CREATE ROLE sentinel_reader WITH LOGIN NOSUPERUSER '
                    'NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L',
                    v_reader_pw
                );
            ELSE
                EXECUTE format(
                    'ALTER ROLE sentinel_reader WITH LOGIN NOSUPERUSER '
                    'NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L',
                    v_reader_pw
                );
            END IF;
        END
        $$;
        """
    )
    op.execute("ALTER ROLE sentinel_reader SET default_transaction_read_only = on")
    op.execute("ALTER ROLE sentinel_reader SET statement_timeout = '8000ms'")
    op.execute("ALTER ROLE sentinel_reader SET plan_cache_mode = force_custom_plan")

    # 2. Star Schema Dimensions & Reference Tables
    op.execute(
        """
        CREATE TABLE dim_regions (
            region_code VARCHAR(16) PRIMARY KEY,
            region_name VARCHAR(64) NOT NULL,
            currency_code VARCHAR(8) NOT NULL,
            timezone VARCHAR(64) NOT NULL
        );

        CREATE TABLE dim_stores (
            store_id INTEGER PRIMARY KEY,
            store_code VARCHAR(32) UNIQUE NOT NULL,
            store_name VARCHAR(128) NOT NULL,
            region_code VARCHAR(16) NOT NULL REFERENCES dim_regions(region_code),
            country VARCHAR(64) NOT NULL,
            city VARCHAR(64) NOT NULL,
            store_format VARCHAR(32) NOT NULL,
            opened_date DATE NOT NULL,
            sqft INTEGER NOT NULL
        );
        CREATE INDEX ix_dim_stores_region ON dim_stores (region_code);

        CREATE TABLE dim_products (
            product_id INTEGER PRIMARY KEY,
            sku VARCHAR(32) UNIQUE NOT NULL,
            product_name VARCHAR(160) NOT NULL,
            category VARCHAR(64) NOT NULL,
            subcategory VARCHAR(64) NOT NULL,
            brand VARCHAR(64) NOT NULL,
            unit_cost NUMERIC(12, 2) NOT NULL,
            list_price NUMERIC(12, 2) NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT TRUE
        );
        CREATE INDEX ix_dim_products_category ON dim_products (category, subcategory);

        CREATE TABLE dim_customers (
            customer_id INTEGER PRIMARY KEY,
            customer_code VARCHAR(32) UNIQUE NOT NULL,
            region_code VARCHAR(16) NOT NULL REFERENCES dim_regions(region_code),
            full_name VARCHAR(128) NOT NULL,
            email VARCHAR(160) NOT NULL,
            phone_number VARCHAR(32) NOT NULL,
            loyalty_tier VARCHAR(24) NOT NULL,
            signup_date DATE NOT NULL
        );
        CREATE INDEX ix_dim_customers_region ON dim_customers (region_code);

        CREATE TABLE price_promo_history (
            promo_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            product_id INTEGER NOT NULL REFERENCES dim_products(product_id),
            region_code VARCHAR(16) NOT NULL REFERENCES dim_regions(region_code),
            effective_from DATE NOT NULL,
            effective_to DATE NOT NULL,
            promo_code VARCHAR(32) NOT NULL,
            discount_pct NUMERIC(5, 2) NOT NULL,
            promo_price NUMERIC(12, 2) NOT NULL
        );
        CREATE INDEX ix_price_promo_lookup
            ON price_promo_history (region_code, product_id, effective_from, effective_to);
        """
    )

    # 3. Declarative Range-Partitioned fact_sales (24 monthly partitions)
    op.execute(
        """
        CREATE TABLE fact_sales (
            sale_id BIGINT NOT NULL,
            sale_date DATE NOT NULL,
            region_code VARCHAR(16) NOT NULL REFERENCES dim_regions(region_code),
            store_id INTEGER NOT NULL REFERENCES dim_stores(store_id),
            product_id INTEGER NOT NULL REFERENCES dim_products(product_id),
            customer_id INTEGER NOT NULL REFERENCES dim_customers(customer_id),
            channel VARCHAR(24) NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price NUMERIC(12, 2) NOT NULL,
            discount_amount NUMERIC(12, 2) NOT NULL,
            gross_revenue NUMERIC(14, 2) NOT NULL,
            net_revenue NUMERIC(14, 2) NOT NULL,
            cogs NUMERIC(14, 2) NOT NULL,
            gross_margin NUMERIC(14, 2) NOT NULL,
            PRIMARY KEY (sale_id, sale_date)
        ) PARTITION BY RANGE (sale_date);

        CREATE INDEX ix_fact_sales_date_region ON fact_sales (sale_date, region_code);
        CREATE INDEX ix_fact_sales_store_date ON fact_sales (store_id, sale_date);
        CREATE INDEX ix_fact_sales_product_date ON fact_sales (product_id, sale_date);
        """
    )

    for part_name, start_iso, end_iso in _partition_bounds():
        op.execute(
            f"""
            CREATE TABLE {part_name}
            PARTITION OF fact_sales
            FOR VALUES FROM ('{start_iso}') TO ('{end_iso}');
            """
        )

    # 4. fact_inventory, semantic_catalog_embeddings, anomaly_alerts
    op.execute(
        """
        CREATE TABLE fact_inventory (
            inventory_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            snapshot_date DATE NOT NULL,
            region_code VARCHAR(16) NOT NULL REFERENCES dim_regions(region_code),
            store_id INTEGER NOT NULL REFERENCES dim_stores(store_id),
            product_id INTEGER NOT NULL REFERENCES dim_products(product_id),
            on_hand_qty INTEGER NOT NULL,
            reorder_point INTEGER NOT NULL,
            stockout_flag BOOLEAN NOT NULL,
            days_of_supply NUMERIC(8, 2) NOT NULL
        );
        CREATE INDEX ix_fact_inventory_date_region
            ON fact_inventory (snapshot_date, region_code);
        CREATE INDEX ix_fact_inventory_store_product_date
            ON fact_inventory (store_id, product_id, snapshot_date);

        CREATE TABLE semantic_catalog_embeddings (
            doc_id VARCHAR(64) PRIMARY KEY,
            object_type VARCHAR(32) NOT NULL,
            object_name VARCHAR(160) NOT NULL,
            description TEXT NOT NULL,
            synonyms TEXT NOT NULL DEFAULT '',
            ddl_context TEXT NOT NULL DEFAULT '',
            embedding vector(1536) NOT NULL,
            search_text_en TSVECTOR GENERATED ALWAYS AS (
                to_tsvector(
                    'english',
                    coalesce(object_name, '') || ' ' ||
                    coalesce(description, '') || ' ' ||
                    coalesce(synonyms, '')
                )
            ) STORED,
            search_text_simple TSVECTOR GENERATED ALWAYS AS (
                to_tsvector(
                    'simple',
                    coalesce(object_name, '') || ' ' ||
                    coalesce(description, '') || ' ' ||
                    coalesce(synonyms, '')
                )
            ) STORED
        );
        CREATE INDEX ix_semantic_catalog_embedding_hnsw
            ON semantic_catalog_embeddings
            USING hnsw (embedding vector_cosine_ops);
        CREATE INDEX ix_semantic_catalog_search_en_gin
            ON semantic_catalog_embeddings
            USING gin (search_text_en);
        CREATE INDEX ix_semantic_catalog_search_simple_gin
            ON semantic_catalog_embeddings
            USING gin (search_text_simple);

        CREATE TABLE anomaly_alerts (
            alert_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            detected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            anomaly_date DATE NOT NULL,
            region_code VARCHAR(16) NOT NULL REFERENCES dim_regions(region_code),
            metric_name VARCHAR(64) NOT NULL,
            dimension_label VARCHAR(128) NOT NULL,
            observed_value NUMERIC(14, 4) NOT NULL,
            baseline_mean NUMERIC(14, 4) NOT NULL,
            baseline_stddev NUMERIC(14, 4) NOT NULL,
            z_score NUMERIC(8, 3) NOT NULL,
            severity VARCHAR(16) NOT NULL,
            summary TEXT NOT NULL,
            status VARCHAR(24) NOT NULL DEFAULT 'OPEN'
        );
        CREATE INDEX ix_anomaly_alerts_region_date
            ON anomaly_alerts (region_code, anomaly_date);
        """
    )

    # 5. Privileges & Fail-Closed FORCE ROW LEVEL SECURITY
    op.execute(
        """
        GRANT USAGE ON SCHEMA public TO sentinel_app, sentinel_reader;
        GRANT SELECT ON dim_regions, dim_stores, dim_products, dim_customers,
            price_promo_history, fact_sales, fact_inventory,
            semantic_catalog_embeddings, anomaly_alerts
            TO sentinel_reader;
        GRANT SELECT, INSERT, UPDATE, DELETE ON dim_regions, dim_stores, dim_products,
            dim_customers, price_promo_history, fact_sales, fact_inventory,
            semantic_catalog_embeddings, anomaly_alerts
            TO sentinel_app;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO sentinel_app;
        """
    )

    # Prevent direct queries against individual child partitions bypassing parent policies
    # and enforce FORCE RLS + region policy on every partition as defense-in-depth.
    for part_name, _, _ in _partition_bounds():
        op.execute(f"REVOKE ALL ON TABLE {part_name} FROM PUBLIC, sentinel_app, sentinel_reader")
        op.execute(f"ALTER TABLE {part_name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {part_name} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {part_name}_region_isolation ON {part_name}
            AS PERMISSIVE
            FOR ALL
            TO PUBLIC
            USING (
                region_code = ANY (
                    string_to_array(
                        NULLIF(current_setting('app.allowed_regions', true), ''),
                        ','
                    )
                )
            )
            WITH CHECK (
                region_code = ANY (
                    string_to_array(
                        NULLIF(current_setting('app.allowed_regions', true), ''),
                        ','
                    )
                )
            );
            """
        )

    for tbl in _RLS_TABLES:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {tbl}_region_isolation ON {tbl}
            AS PERMISSIVE
            FOR ALL
            TO PUBLIC
            USING (
                region_code = ANY (
                    string_to_array(
                        NULLIF(current_setting('app.allowed_regions', true), ''),
                        ','
                    )
                )
            )
            WITH CHECK (
                region_code = ANY (
                    string_to_array(
                        NULLIF(current_setting('app.allowed_regions', true), ''),
                        ','
                    )
                )
            );
            """
        )

    # 6. Tamper-Evident Audit Ledger (audit.query_ledger)
    op.execute(
        """
        CREATE SCHEMA audit AUTHORIZATION audit_owner;

        CREATE TABLE audit.query_ledger (
            seq_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            entry_id UUID NOT NULL UNIQUE,
            event_ts_utc VARCHAR(32) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            persona VARCHAR(64) NOT NULL,
            role VARCHAR(64) NOT NULL,
            allowed_regions VARCHAR(128) NOT NULL,
            pii_cleared BOOLEAN NOT NULL,
            prompt_hash VARCHAR(64) NOT NULL,
            executed_sql TEXT NOT NULL,
            status VARCHAR(32) NOT NULL,
            row_count INTEGER NOT NULL DEFAULT 0,
            subplans_removed INTEGER NOT NULL DEFAULT 0,
            prev_hash VARCHAR(64) NOT NULL UNIQUE,
            entry_hash VARCHAR(64) NOT NULL,
            metadata JSONB NOT NULL DEFAULT '{}'::jsonb
        );

        ALTER TABLE audit.query_ledger OWNER TO audit_owner;
        CREATE INDEX ix_audit_query_ledger_created_at ON audit.query_ledger (created_at DESC);

        CREATE OR REPLACE FUNCTION audit.reject_ledger_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION
                'audit.query_ledger is append-only; UPDATE, DELETE, and TRUNCATE are prohibited'
                USING ERRCODE = '42501';
        END;
        $$;

        ALTER FUNCTION audit.reject_ledger_mutation() OWNER TO audit_owner;

        CREATE TRIGGER trg_audit_reject_row_mutation
            BEFORE UPDATE OR DELETE ON audit.query_ledger
            FOR EACH ROW
            EXECUTE FUNCTION audit.reject_ledger_mutation();

        CREATE TRIGGER trg_audit_reject_truncate
            BEFORE TRUNCATE ON audit.query_ledger
            FOR EACH STATEMENT
            EXECUTE FUNCTION audit.reject_ledger_mutation();

        ALTER TABLE audit.query_ledger ENABLE ALWAYS TRIGGER trg_audit_reject_row_mutation;
        ALTER TABLE audit.query_ledger ENABLE ALWAYS TRIGGER trg_audit_reject_truncate;

        REVOKE ALL ON SCHEMA audit FROM PUBLIC, sentinel_reader;
        REVOKE ALL ON audit.query_ledger FROM PUBLIC, sentinel_reader;
        REVOKE UPDATE, DELETE, TRUNCATE ON audit.query_ledger FROM PUBLIC, sentinel_app;
        GRANT USAGE ON SCHEMA audit TO sentinel_app;
        GRANT SELECT, INSERT ON audit.query_ledger TO sentinel_app;
        GRANT USAGE, SELECT ON SEQUENCE audit.query_ledger_seq_id_seq TO sentinel_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS audit CASCADE")
    for tbl in _RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {tbl}_region_isolation ON {tbl}")
    op.execute("DROP TABLE IF EXISTS anomaly_alerts")
    op.execute("DROP TABLE IF EXISTS semantic_catalog_embeddings")
    op.execute("DROP TABLE IF EXISTS fact_inventory")
    op.execute("DROP TABLE IF EXISTS fact_sales CASCADE")
    op.execute("DROP TABLE IF EXISTS price_promo_history")
    op.execute("DROP TABLE IF EXISTS dim_customers")
    op.execute("DROP TABLE IF EXISTS dim_products")
    op.execute("DROP TABLE IF EXISTS dim_stores")
    op.execute("DROP TABLE IF EXISTS dim_regions")
