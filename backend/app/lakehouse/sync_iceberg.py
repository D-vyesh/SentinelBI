"""PyIceberg SQLite catalog exporter and DuckDB 2.0 iceberg_scan parity service.

Purpose:
    Exports PostgreSQL `fact_sales` rows into a local Apache Iceberg table partitioned by
    `(region_code, month(sale_date))` and verifies row-count parity via DuckDB 2.0.

Responsibilities:
    - Guards against RLS-masked empty exports by validating positive row count under explicit
      transaction-local `app.allowed_regions` context before mutating the Iceberg catalog.
    - Streams batches from a server-side PostgreSQL cursor into PyArrow tables and appends them
      to the `retail.fact_sales` Iceberg table backed by `pyiceberg_catalog.db`.
    - Normalizes file URI metadata paths across Windows and POSIX for DuckDB `iceberg_scan`.

Dependencies:
    - `duckdb`, `psycopg`, `pyarrow`, `pyiceberg`, `app.core.config`, and `app.db.session`.

Integration:
    Executed via CLI (`python -m app.lakehouse.sync_iceberg`) during warehouse seeding and
    tested by `tests/integration/test_warehouse_rls_audit_iceberg.py`.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import psycopg
import pyarrow as pa
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.exceptions import NamespaceAlreadyExistsError, NoSuchTableError
from pyiceberg.partitioning import PartitionField, PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.transforms import IdentityTransform, MonthTransform
from pyiceberg.types import (
    DateType,
    DoubleType,
    IntegerType,
    LongType,
    NestedField,
    StringType,
)

from app.core.config import get_settings
from app.db.session import to_libpq_url

_ICEBERG_SCHEMA = Schema(
    NestedField(1, "sale_id", LongType(), required=True),
    NestedField(2, "sale_date", DateType(), required=True),
    NestedField(3, "region_code", StringType(), required=True),
    NestedField(4, "store_id", IntegerType(), required=True),
    NestedField(5, "product_id", IntegerType(), required=True),
    NestedField(6, "customer_id", IntegerType(), required=True),
    NestedField(7, "channel", StringType(), required=True),
    NestedField(8, "quantity", IntegerType(), required=True),
    NestedField(9, "unit_price", DoubleType(), required=True),
    NestedField(10, "discount_amount", DoubleType(), required=True),
    NestedField(11, "gross_revenue", DoubleType(), required=True),
    NestedField(12, "net_revenue", DoubleType(), required=True),
    NestedField(13, "cogs", DoubleType(), required=True),
    NestedField(14, "gross_margin", DoubleType(), required=True),
)

_ARROW_SCHEMA = pa.schema(
    [
        pa.field("sale_id", pa.int64(), nullable=False),
        pa.field("sale_date", pa.date32(), nullable=False),
        pa.field("region_code", pa.string(), nullable=False),
        pa.field("store_id", pa.int32(), nullable=False),
        pa.field("product_id", pa.int32(), nullable=False),
        pa.field("customer_id", pa.int32(), nullable=False),
        pa.field("channel", pa.string(), nullable=False),
        pa.field("quantity", pa.int32(), nullable=False),
        pa.field("unit_price", pa.float64(), nullable=False),
        pa.field("discount_amount", pa.float64(), nullable=False),
        pa.field("gross_revenue", pa.float64(), nullable=False),
        pa.field("net_revenue", pa.float64(), nullable=False),
        pa.field("cogs", pa.float64(), nullable=False),
        pa.field("gross_margin", pa.float64(), nullable=False),
    ]
)


def _catalog(lakehouse_dir: Path) -> SqlCatalog:
    lakehouse_dir.mkdir(parents=True, exist_ok=True)
    warehouse_dir = (lakehouse_dir / "warehouse").resolve()
    warehouse_dir.mkdir(parents=True, exist_ok=True)
    catalog_db = (lakehouse_dir / "pyiceberg_catalog.db").resolve()
    return SqlCatalog(
        "sentinelbi_local",
        **{
            "uri": f"sqlite:///{catalog_db.as_posix()}",
            "warehouse": warehouse_dir.as_posix(),
        },
    )


def _normalize_metadata_path(metadata_location: str) -> str:
    if metadata_location.startswith("file:///"):
        stripped = metadata_location[len("file:///") :]
        # Handle POSIX leading slash vs Windows drive path (e.g. D:/... vs /tmp/...)
        if len(stripped) >= 2 and stripped[1] == ":":
            return stripped
        return "/" + stripped
    if metadata_location.startswith("file://"):
        return metadata_location[len("file://") :]
    return metadata_location


def _connect_duckdb_iceberg() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    try:
        con.execute("LOAD iceberg;")
    except duckdb.Error:
        con.execute("INSTALL iceberg; LOAD iceberg;")
    return con


def sync_fact_sales_to_iceberg(batch_size: int = 100_000) -> dict[str, int | str]:
    """Export Postgres fact_sales into a region+month-partitioned PyIceberg table."""
    settings = get_settings()
    admin_url = to_libpq_url(settings.resolved_database_admin_url)

    partition_spec = PartitionSpec(
        PartitionField(
            source_id=3,
            field_id=1000,
            transform=IdentityTransform(),
            name="region_code",
        ),
        PartitionField(
            source_id=2,
            field_id=1001,
            transform=MonthTransform(),
            name="sale_month",
        ),
    )

    catalog = _catalog(settings.lakehouse_dir)
    table = None
    pg_count = 0

    with psycopg.connect(admin_url) as pg_conn:
        with pg_conn.cursor() as check_cur:
            # Explicit regional context ensures non-superuser jobs pass FORCE RLS policies.
            check_cur.execute(
                "SELECT set_config('app.allowed_regions', 'APAC,EMEA,NA,LATAM', true)"
            )
            check_cur.execute("SELECT COUNT(*) FROM fact_sales")
            count_row = check_cur.fetchone()
            expected_pg_rows = int(count_row[0]) if count_row else 0
            if expected_pg_rows <= 0:
                raise RuntimeError(
                    "Refusing Iceberg sync: Postgres fact_sales returned 0 rows "
                    "(verify seeding and RLS context)."
                )

        try:
            catalog.create_namespace("retail")
        except NamespaceAlreadyExistsError:
            pass

        identifier = "retail.fact_sales"
        try:
            catalog.drop_table(identifier)
        except NoSuchTableError:
            pass

        table = catalog.create_table(
            identifier=identifier,
            schema=_ICEBERG_SCHEMA,
            partition_spec=partition_spec,
        )

        with pg_conn.cursor(name="iceberg_export_cur") as cur:
            cur.itersize = batch_size
            cur.execute(
                """
                SELECT
                    sale_id,
                    sale_date,
                    region_code,
                    store_id,
                    product_id,
                    customer_id,
                    channel,
                    quantity,
                    unit_price::double precision,
                    discount_amount::double precision,
                    gross_revenue::double precision,
                    net_revenue::double precision,
                    cogs::double precision,
                    gross_margin::double precision
                FROM fact_sales
                ORDER BY sale_date, sale_id
                """
            )
            while True:
                rows = cur.fetchmany(batch_size)
                if not rows:
                    break
                pg_count += len(rows)
                # Transpose row tuples into columnar buffers in C via zip(*rows).
                cols = zip(*rows, strict=True)
                arrow_tbl = pa.Table.from_arrays(
                    [
                        pa.array(col, type=field.type)
                        for col, field in zip(cols, _ARROW_SCHEMA, strict=True)
                    ],
                    schema=_ARROW_SCHEMA,
                )
                table.append(arrow_tbl)

    if pg_count != expected_pg_rows:
        raise RuntimeError(
            f"Export row count mismatch: expected={expected_pg_rows}, exported={pg_count}"
        )

    iceberg_count = query_iceberg_row_count(settings.lakehouse_dir)
    if iceberg_count != pg_count:
        raise RuntimeError(
            f"Iceberg parity mismatch: Postgres fact_sales={pg_count}, DuckDB={iceberg_count}"
        )

    return {
        "postgres_rows": pg_count,
        "iceberg_rows": iceberg_count,
        "metadata_location": table.metadata_location,
    }


def get_iceberg_metadata_path(lakehouse_dir: Path | None = None) -> str:
    """Return normalized metadata JSON path for retail.fact_sales."""
    target_dir = lakehouse_dir or get_settings().lakehouse_dir
    catalog = _catalog(target_dir)
    table = catalog.load_table("retail.fact_sales")
    return _normalize_metadata_path(table.metadata_location)


def query_iceberg_row_count(lakehouse_dir: Path | None = None) -> int:
    """Query retail.fact_sales snapshot count via DuckDB 2.0 iceberg_scan."""
    meta_path = get_iceberg_metadata_path(lakehouse_dir)

    con = _connect_duckdb_iceberg()
    try:
        row = con.execute(
            "SELECT COUNT(*) FROM iceberg_scan(?)",
            [meta_path],
        ).fetchone()
        return int(row[0]) if row else 0
    finally:
        con.close()


def main() -> None:
    result = sync_fact_sales_to_iceberg()
    print(f"Synced Iceberg snapshot and verified DuckDB parity: {result}")


if __name__ == "__main__":
    main()
