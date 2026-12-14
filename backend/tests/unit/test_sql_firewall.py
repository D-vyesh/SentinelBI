"""Unit tests for the SQLGlot[c] Governance Firewall (allowlist, scope, qualify, PII, LIMIT)."""

from __future__ import annotations

import pytest

from app.governance.personas import resolve_persona
from app.governance.sql_firewall import SqlFirewall


@pytest.fixture
def firewall() -> SqlFirewall:
    return SqlFirewall.from_default_catalog()


@pytest.mark.parametrize(
    ("bad_sql", "expected_code"),
    [
        ("", "EMPTY_SQL"),
        ("   ;  ", "EMPTY_SQL"),
        ("SELECT 1; DROP TABLE fact_sales", "MULTI_STATEMENT"),
        ("DELETE FROM fact_sales WHERE sale_id = 1", "NON_READ_ROOT"),
        ("UPDATE dim_stores SET city = 'X'", "NON_READ_ROOT"),
        ("INSERT INTO dim_regions VALUES ('X','X','USD','UTC')", "NON_READ_ROOT"),
        ("DROP TABLE fact_sales", "NON_READ_ROOT"),
        ("TRUNCATE TABLE fact_sales", "NON_READ_ROOT"),
        ("COPY fact_sales TO PROGRAM 'whoami'", "NON_READ_ROOT"),
        ("SELECT * INTO hacked_table FROM fact_sales", "BANNED_AST_NODE"),
        ("SELECT pg_read_file('/etc/passwd')", "BANNED_FUNCTION"),
        ("SELECT pg_ls_dir('.')", "BANNED_FUNCTION"),
        ("SELECT pg_sleep(10)", "BANNED_FUNCTION"),
        (
            "SELECT set_config('app.allowed_regions', 'APAC,EMEA,NA,LATAM', false)",
            "BANNED_FUNCTION",
        ),
        ("SELECT current_setting('app.allowed_regions', true)", "BANNED_FUNCTION"),
        ("SELECT dblink('host=evil', 'select 1')", "BANNED_FUNCTION"),
        ("SELECT * FROM audit.query_ledger", "FORBIDDEN_SCHEMA"),
        ("SELECT * FROM pg_catalog.pg_roles", "FORBIDDEN_SCHEMA"),
        ("SELECT * FROM information_schema.tables", "FORBIDDEN_SCHEMA"),
        ("SELECT * FROM langgraph.checkpoints", "FORBIDDEN_SCHEMA"),
        ("SELECT * FROM fact_sales_2025_01", "DIRECT_PARTITION_ACCESS"),
        ("SELECT * FROM nonexistent_secret_table", "UNKNOWN_TABLE"),
        (
            "SELECT 1 FROM fact_sales WHERE EXISTS (SELECT 1 FROM audit.query_ledger)",
            "FORBIDDEN_SCHEMA",
        ),
    ],
)
def test_firewall_blocks_sqli_dml_side_channels_and_forbidden_tables(
    firewall: SqlFirewall,
    bad_sql: str,
    expected_code: str,
) -> None:
    vp = resolve_persona("Global_VP")
    result = firewall.validate_and_rewrite(bad_sql, vp)
    assert result.allowed is False
    assert result.violation_code == expected_code
    assert result.validated_sql is None


def test_firewall_allows_legitimate_cte_and_extracts_only_physical_tables(
    firewall: SqlFirewall,
) -> None:
    apac = resolve_persona("APAC_Manager")
    sql = """
    WITH regional_rev AS (
        SELECT region_code, SUM(net_revenue) AS total_rev
        FROM fact_sales
        GROUP BY region_code
    )
    SELECT r.region_code, rr.total_rev
    FROM regional_rev rr
    JOIN dim_regions r ON r.region_code = rr.region_code
    """
    result = firewall.validate_and_rewrite(sql, apac)
    assert result.allowed is True
    assert result.validated_sql is not None
    assert sorted(result.physical_tables) == ["dim_regions", "fact_sales"]
    assert "LIMIT 1000" in result.validated_sql


def test_firewall_expands_star_and_masks_pii_for_non_pii_persona(
    firewall: SqlFirewall,
) -> None:
    apac = resolve_persona("APAC_Manager")
    result = firewall.validate_and_rewrite("SELECT * FROM dim_customers LIMIT 10", apac)
    assert result.allowed is True
    assert result.validated_sql is not None
    assert sorted(result.masked_columns) == [
        "dim_customers.email",
        "dim_customers.full_name",
        "dim_customers.phone_number",
    ]
    assert "***REDACTED***" in result.validated_sql
    assert "LIMIT 10" in result.validated_sql
    # Ensure raw column references to PII are gone from SELECT
    assert "dim_customers.email" not in result.validated_sql
    assert "dim_customers.phone_number" not in result.validated_sql
    assert "dim_customers.full_name" not in result.validated_sql


def test_firewall_blocks_pii_side_channel_in_where_order_and_functions(
    firewall: SqlFirewall,
) -> None:
    apac = resolve_persona("APAC_Manager")
    for risky_sql in (
        "SELECT customer_id FROM dim_customers WHERE email LIKE '%@example.com'",
        "SELECT customer_id FROM dim_customers ORDER BY full_name",
        "SELECT SUBSTRING(email, 1, 4) FROM dim_customers",
        "SELECT customer_id FROM dim_customers GROUP BY customer_id, phone_number",
        "SELECT c FROM dim_customers c LIMIT 5",
        "SELECT CAST(c AS TEXT) FROM dim_customers c LIMIT 5",
        "SELECT c::text FROM dim_customers c LIMIT 5",
        "SELECT CAST(dim_customers AS TEXT) FROM dim_customers LIMIT 5",
        "SELECT (c).email FROM dim_customers c LIMIT 5",
        "SELECT customer_id FROM dim_customers c WHERE c::text LIKE '%@%' LIMIT 5",
        "WITH t AS (SELECT c AS rec FROM dim_customers c) SELECT rec FROM t LIMIT 5",
        (
            "SELECT DISTINCT ON (email) customer_id, 'x' AS email "
            "FROM dim_customers ORDER BY email, customer_id"
        ),
    ):
        res = firewall.validate_and_rewrite(risky_sql, apac)
        assert res.allowed is False, f"Expected block for: {risky_sql}"
        assert res.violation_code in {"PII_UNAUTHORIZED", "BANNED_AST_NODE"}


@pytest.mark.parametrize(
    ("attack_sql", "expected_code"),
    [
        ("SELECT CAST('audit.query_ledger' AS regclass) FROM dim_regions", "BANNED_CAST_TYPE"),
        ("SELECT pg_catalog.lower(region_code) FROM dim_regions", "BANNED_AST_NODE"),
        ("SELECT (c).email FROM dim_customers c", "BANNED_AST_NODE"),
        (
            "SELECT * FROM XMLTABLE('/a' PASSING '<a/>' COLUMNS x text PATH '.')",
            "BANNED_AST_NODE",
        ),
        ("SELECT r FROM dim_regions r LIMIT 5", "UNSAFE_WHOLE_ROW_REF"),
    ],
)
def test_firewall_blocks_catalog_oid_casts_dot_access_xmltable_and_whole_row_refs(
    firewall: SqlFirewall,
    attack_sql: str,
    expected_code: str,
) -> None:
    vp = resolve_persona("Global_VP")
    res = firewall.validate_and_rewrite(attack_sql, vp)
    assert res.allowed is False
    assert res.violation_code == expected_code
    assert res.validated_sql is None


def test_firewall_block_mode_rejects_select_star_on_dim_customers(
    firewall: SqlFirewall,
) -> None:
    strict_fw = SqlFirewall.from_default_catalog(pii_mode="block")
    apac = resolve_persona("APAC_Manager")
    res = strict_fw.validate_and_rewrite("SELECT * FROM dim_customers", apac)
    assert res.allowed is False
    assert res.violation_code == "PII_UNAUTHORIZED"


def test_firewall_allows_pii_for_global_vp_and_clamps_limit(
    firewall: SqlFirewall,
) -> None:
    vp = resolve_persona("Global_VP")
    res = firewall.validate_and_rewrite(
        "SELECT customer_id, full_name, email FROM dim_customers LIMIT 50000",
        vp,
    )
    assert res.allowed is True
    assert res.validated_sql is not None
    assert res.masked_columns == []
    assert "LIMIT 1000" in res.validated_sql
    assert result_has_no_redaction(res.validated_sql)


def result_has_no_redaction(sql: str) -> bool:
    return "***REDACTED***" not in sql


def test_firewall_handles_union_and_masks_cte_pii(firewall: SqlFirewall) -> None:
    apac = resolve_persona("APAC_Manager")
    cte_sql = """
    WITH cust AS (
        SELECT customer_id, email AS contact_email, loyalty_tier
        FROM dim_customers
    )
    SELECT customer_id, contact_email, loyalty_tier FROM cust
    """
    res = firewall.validate_and_rewrite(cte_sql, apac)
    assert res.allowed is True
    assert res.validated_sql is not None
    assert "dim_customers.email" in res.masked_columns
    assert "***REDACTED***" in res.validated_sql

    union_sql = "SELECT region_code FROM dim_stores UNION SELECT region_code FROM dim_regions"
    u_res = firewall.validate_and_rewrite(union_sql, apac)
    assert u_res.allowed is True
    assert u_res.validated_sql is not None
    assert sorted(u_res.physical_tables) == ["dim_regions", "dim_stores"]
    assert "LIMIT 1000" in u_res.validated_sql
