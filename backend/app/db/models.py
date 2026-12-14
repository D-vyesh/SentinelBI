"""SQLAlchemy 2.x ORM models for the SentinelBI warehouse, semantic catalog, and audit ledger.

Purpose:
    Declares the canonical relational metadata for retail dimensions, partitioned sales facts,
    inventory snapshots, hybrid vector/tsvector catalog embeddings, anomaly alerts, and the
    tamper-evident audit ledger.

Responsibilities:
    - Provides `Base.metadata` for Alembic migrations and offline schema catalog construction.
    - Maps PostgreSQL-specific column types (`pgvector.Vector`, `TSVECTOR`, `JSONB`, `UUID`).

Dependencies:
    - `sqlalchemy`, `pgvector.sqlalchemy`, and `sqlalchemy.dialects.postgresql`.

Integration:
    Consumed by `alembic/env.py` for target metadata and by
    `app.semantic.loader.build_catalog_from_sqlalchemy` for offline CertyFAST checks.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base for SentinelBI ORM models."""


class DimRegion(Base):
    """Retail operating region dimension."""

    __tablename__ = "dim_regions"

    region_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    region_name: Mapped[str] = mapped_column(String(64), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(8), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)


class DimStore(Base):
    """Physical and omnichannel store hub dimension (FORCE RLS on region_code)."""

    __tablename__ = "dim_stores"

    store_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    store_name: Mapped[str] = mapped_column(String(128), nullable=False)
    region_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("dim_regions.region_code"), nullable=False
    )
    country: Mapped[str] = mapped_column(String(64), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False)
    store_format: Mapped[str] = mapped_column(String(32), nullable=False)
    opened_date: Mapped[date] = mapped_column(Date, nullable=False)
    sqft: Mapped[int] = mapped_column(Integer, nullable=False)


class DimProduct(Base):
    """Retail SKU dimension."""

    __tablename__ = "dim_products"

    product_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    product_name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    subcategory: Mapped[str] = mapped_column(String(64), nullable=False)
    brand: Mapped[str] = mapped_column(String(64), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    list_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class DimCustomer(Base):
    """Synthetic customer dimension with PII columns (FORCE RLS on region_code)."""

    __tablename__ = "dim_customers"

    customer_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    region_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("dim_regions.region_code"), nullable=False
    )
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    email: Mapped[str] = mapped_column(String(160), nullable=False)
    phone_number: Mapped[str] = mapped_column(String(32), nullable=False)
    loyalty_tier: Mapped[str] = mapped_column(String(24), nullable=False)
    signup_date: Mapped[date] = mapped_column(Date, nullable=False)


class PricePromoHistory(Base):
    """Promotional price window history (FORCE RLS on region_code)."""

    __tablename__ = "price_promo_history"

    promo_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    product_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dim_products.product_id"), nullable=False
    )
    region_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("dim_regions.region_code"), nullable=False
    )
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date] = mapped_column(Date, nullable=False)
    promo_code: Mapped[str] = mapped_column(String(32), nullable=False)
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    promo_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)


class FactSale(Base):
    """Monthly range-partitioned sales fact table (FORCE RLS on region_code)."""

    __tablename__ = "fact_sales"
    __table_args__ = {"postgresql_partition_by": "RANGE (sale_date)"}

    sale_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sale_date: Mapped[date] = mapped_column(Date, primary_key=True)
    region_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("dim_regions.region_code"), nullable=False
    )
    store_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dim_stores.store_id"), nullable=False
    )
    product_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dim_products.product_id"), nullable=False
    )
    customer_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dim_customers.customer_id"), nullable=False
    )
    channel: Mapped[str] = mapped_column(String(24), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    gross_revenue: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    net_revenue: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    cogs: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    gross_margin: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)


class FactInventory(Base):
    """Store-SKU periodic inventory snapshots (FORCE RLS on region_code)."""

    __tablename__ = "fact_inventory"

    inventory_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    region_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("dim_regions.region_code"), nullable=False
    )
    store_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dim_stores.store_id"), nullable=False
    )
    product_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dim_products.product_id"), nullable=False
    )
    on_hand_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    reorder_point: Mapped[int] = mapped_column(Integer, nullable=False)
    stockout_flag: Mapped[bool] = mapped_column(Boolean, nullable=False)
    days_of_supply: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False)


class SemanticCatalogEmbedding(Base):
    """Hybrid pgvector + dual tsvector catalog for schema & metric retrieval."""

    __tablename__ = "semantic_catalog_embeddings"

    doc_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    synonyms: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ddl_context: Mapped[str] = mapped_column(Text, nullable=False, default="")
    embedding: Mapped[Any] = mapped_column(Vector(1536), nullable=False)
    search_text_en: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('english', coalesce(object_name, '') || ' ' || "
            "coalesce(description, '') || ' ' || coalesce(synonyms, ''))",
            persisted=True,
        ),
    )
    search_text_simple: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple', coalesce(object_name, '') || ' ' || "
            "coalesce(description, '') || ' ' || coalesce(synonyms, ''))",
            persisted=True,
        ),
    )


class AnomalyAlert(Base):
    """Detected Z-score operational/FinOps anomalies (FORCE RLS on region_code)."""

    __tablename__ = "anomaly_alerts"

    alert_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    anomaly_date: Mapped[date] = mapped_column(Date, nullable=False)
    region_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("dim_regions.region_code"), nullable=False
    )
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False)
    dimension_label: Mapped[str] = mapped_column(String(128), nullable=False)
    observed_value: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    baseline_mean: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    baseline_stddev: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    z_score: Mapped[Decimal] = mapped_column(Numeric(8, 3), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OPEN")


class AuditQueryLedger(Base):
    """Append-only cryptographic audit ledger owned by NOLOGIN role audit_owner."""

    __tablename__ = "query_ledger"
    __table_args__ = {"schema": "audit"}

    seq_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    entry_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), unique=True, nullable=False)
    event_ts_utc: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    persona: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False)
    allowed_regions: Mapped[str] = mapped_column(String(128), nullable=False)
    pii_cleared: Mapped[bool] = mapped_column(Boolean, nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    executed_sql: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    subplans_removed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prev_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict
    )
