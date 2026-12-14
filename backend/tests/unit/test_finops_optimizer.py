"""Unit and live-EXPLAIN tests for the FinOps SARGable Optimizer & Cost Analyzer."""

from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.db.session import create_reader_engine
from app.finops.optimizer import (
    FinOpsOptimizer,
    analyze_explain_plan,
    compute_simulated_finops_cost,
)
from app.governance.personas import resolve_persona


@pytest.fixture
def optimizer() -> FinOpsOptimizer:
    return FinOpsOptimizer()


def test_rewrites_extract_year_and_month_to_half_open_range(optimizer: FinOpsOptimizer) -> None:
    sql = (
        "SELECT region_code, SUM(net_revenue) AS rev "
        "FROM fact_sales "
        "WHERE EXTRACT(YEAR FROM sale_date) = 2026 AND EXTRACT(MONTH FROM sale_date) = 11 "
        "GROUP BY region_code"
    )
    optimized, rewrites = optimizer.rewrite_sql(sql)
    assert "sargable_extract_year_month" in rewrites
    assert "EXTRACT" not in optimized.upper()
    assert "2026-11-01" in optimized
    assert "2026-12-01" in optimized
    assert ">=" in optimized and "<" in optimized


def test_rewrites_extract_december_rollover_and_standalone_year(
    optimizer: FinOpsOptimizer,
) -> None:
    dec_sql = (
        "SELECT COUNT(*) FROM fact_sales "
        "WHERE EXTRACT(MONTH FROM fact_sales.sale_date) = 12 "
        "AND 2025 = EXTRACT(YEAR FROM fact_sales.sale_date)"
    )
    dec_opt, dec_rewrites = optimizer.rewrite_sql(dec_sql)
    assert "sargable_extract_year_month" in dec_rewrites
    assert "2025-12-01" in dec_opt
    assert "2026-01-01" in dec_opt

    yr_sql = "SELECT COUNT(*) FROM fact_sales WHERE EXTRACT(YEAR FROM sale_date) = 2026"
    yr_opt, yr_rewrites = optimizer.rewrite_sql(yr_sql)
    assert "sargable_extract_year" in yr_rewrites
    assert "2026-01-01" in yr_opt
    assert "2027-01-01" in yr_opt


def test_rewrites_date_trunc_month_quarter_and_year(optimizer: FinOpsOptimizer) -> None:
    m_sql = (
        "SELECT SUM(net_revenue) FROM fact_sales "
        "WHERE DATE_TRUNC('month', sale_date) = DATE '2026-11-01'"
    )
    m_opt, m_rewrites = optimizer.rewrite_sql(m_sql)
    assert "sargable_date_trunc_month" in m_rewrites
    assert "DATE_TRUNC" not in m_opt.upper()
    assert "2026-11-01" in m_opt and "2026-12-01" in m_opt

    q_sql = (
        "SELECT SUM(net_revenue) FROM fact_sales "
        "WHERE DATE_TRUNC('quarter', sale_date) = DATE '2026-10-01'"
    )
    q_opt, q_rewrites = optimizer.rewrite_sql(q_sql)
    assert "sargable_date_trunc_quarter" in q_rewrites
    assert "2026-10-01" in q_opt and "2027-01-01" in q_opt


def test_projection_pruner_removes_unused_cte_columns(optimizer: FinOpsOptimizer) -> None:
    sql = """
    WITH base AS (
        SELECT sale_id, sale_date, region_code, channel, net_revenue, cogs, gross_margin
        FROM fact_sales
        WHERE sale_date >= DATE '2026-11-01' AND sale_date < DATE '2026-12-01'
    )
    SELECT base.region_code, SUM(base.net_revenue) AS total_rev
    FROM base
    GROUP BY base.region_code
    """
    optimized, rewrites = optimizer.rewrite_sql(sql)
    assert "projection_pruning" in rewrites
    assert "cogs" not in optimized.lower()
    assert "gross_margin" not in optimized.lower()
    assert "channel" not in optimized.lower()
    assert "region_code" in optimized.lower()
    assert "net_revenue" in optimized.lower()


def test_analyze_explain_plan_tree_and_cost_formula() -> None:
    sample_plan = [
        {
            "Plan": {
                "Node Type": "Append",
                "Startup Cost": 0.0,
                "Total Cost": 10000.0,
                "Plan Rows": 100,
                "Plan Width": 64,
                "Subplans Removed": 22,
                "Plans": [
                    {
                        "Node Type": "Seq Scan",
                        "Relation Name": "fact_sales_2026_11",
                        "Startup Cost": 0.0,
                        "Total Cost": 500.0,
                        "Plan Rows": 20000,
                        "Plan Width": 40,
                    },
                    {
                        "Node Type": "Index Scan",
                        "Relation Name": "fact_sales_2026_12",
                        "Startup Cost": 0.4,
                        "Total Cost": 200.0,
                        "Plan Rows": 10000,
                        "Plan Width": 40,
                    },
                ],
            }
        }
    ]
    metrics = analyze_explain_plan(sample_plan)
    assert metrics.total_cost == 10000.0
    assert metrics.seq_scan_count == 1
    assert metrics.index_scan_count == 1
    assert metrics.seq_scan_relations == ["fact_sales_2026_11"]
    assert metrics.explicit_subplans_removed == 22
    assert metrics.partitions_scanned == 2
    assert metrics.leaf_bytes == (20000 * 40) + (10000 * 40)
    cu, usd = compute_simulated_finops_cost(metrics.total_cost, metrics.scanned_mb)
    assert metrics.estimated_cu_seconds == cu
    assert metrics.estimated_usd_per_1k_runs == usd


async def test_live_explain_proves_23_of_24_partition_pruning_on_postgres() -> None:
    """Live PostgreSQL 18 EXPLAIN confirms SARGable rewrite prunes 23/24 partitions."""
    settings = get_settings()
    reader_engine = create_reader_engine(settings, pool_size=2, max_overflow=0)
    optimizer = FinOpsOptimizer()
    vp = resolve_persona("Global_VP")
    try:
        unoptimized_sql = (
            "SELECT fact_sales.region_code, SUM(fact_sales.net_revenue) AS net_rev "
            "FROM fact_sales "
            "WHERE EXTRACT(YEAR FROM fact_sales.sale_date) = 2026 "
            "AND EXTRACT(MONTH FROM fact_sales.sale_date) = 11 "
            "GROUP BY fact_sales.region_code LIMIT 1000"
        )
        result = await optimizer.optimize_and_explain(unoptimized_sql, reader_engine, vp)
        assert "sargable_extract_year_month" in result.rewrites_applied
        assert result.before_plan is not None
        assert result.after_plan is not None
        assert result.before_plan.partitions_scanned == 24
        assert result.after_plan.partitions_scanned == 1
        assert result.subplans_removed == 23
        assert result.after_plan.total_cost < result.before_plan.total_cost
        assert result.estimated_cu_saved_pct > 50.0
    finally:
        await reader_engine.dispose()
