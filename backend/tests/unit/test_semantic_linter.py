"""Unit tests for dbt MetricFlow v1.12+ loader, 5-category CertyFAST linter, and lineage DAG."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.semantic.linter import (
    CertyFastLinter,
    export_governance_json,
    export_governance_markdown,
    write_governance_docs,
)
from app.semantic.loader import (
    build_catalog_from_sqlalchemy,
    compile_metric_sql,
    load_semantic_registry,
)
from app.semantic.models import (
    ColumnConfig,
    ColumnMeta,
    ColumnSpec,
    DimensionSpec,
    EntitySpec,
    LintCategory,
    MetricConfig,
    MetricInputSpec,
    MetricMeta,
    MetricSpec,
    SemanticModelSpec,
    SemanticRegistry,
)

EXPECTED_GOVERNED_METRICS = {
    "net_revenue",
    "gross_margin_amt",
    "gross_margin_pct",
    "stockout_rate",
    "avg_order_value",
    "promo_discount_rate",
    "yoy_revenue_growth",
    "total_units_sold",
    "avg_days_of_supply",
    "revenue_per_customer",
}


def _load_clean_repo_registry() -> tuple[SemanticRegistry, CertyFastLinter]:
    settings = get_settings()
    registry, loader_findings = load_semantic_registry(settings.semantic_dir)
    assert loader_findings == []
    return registry, CertyFastLinter()


def test_repo_semantic_specs_pass_all_five_certyfast_categories() -> None:
    """Verify real semantic/ YAML specs achieve 100/100 across all 5 CertyFAST categories."""
    registry, linter = _load_clean_repo_registry()
    warehouse = build_catalog_from_sqlalchemy()
    report = linter.lint(registry, warehouse)

    assert report.model_count == 8
    assert report.governed_metric_count == 10
    assert set(registry.governed_metrics.keys()) == EXPECTED_GOVERNED_METRICS
    assert report.passed is True
    assert report.error_count == 0
    assert report.warning_count == 0
    assert report.health_score == 100
    assert len(report.categories) == 5
    assert all(cat.score == 20 for cat in report.categories)


def test_certyfast_category_1_schema_drift_detection() -> None:
    """Verify Category 1 flags missing tables, columns, bad time dims, and invalid measure exprs."""
    registry, linter = _load_clean_repo_registry()
    warehouse = build_catalog_from_sqlalchemy()

    mutated = registry.model_copy(deep=True)
    # 1. Nonexistent table
    mutated.models["fact_nonexistent"] = SemanticModelSpec(
        name="fact_nonexistent",
        description="Drifted phantom table",
        columns=[
            ColumnSpec(
                name="id",
                description="PK",
                entity=EntitySpec(type="primary", name="phantom"),
            )
        ],
    )
    # 2. Nonexistent column + missing granularity on time dim + non-temporal time dim
    mutated.models["fact_sales"].columns.append(
        ColumnSpec(name="ghost_column", description="Does not exist in Postgres")
    )
    mutated.models["fact_sales"].columns.append(
        ColumnSpec(
            name="channel",
            description="Wrongly tagged as time dim without granularity",
            dimension=DimensionSpec(type="time", name="bad_time_dim"),
        )
    )
    # 3. Measure referencing missing column + SUM on non-numeric column
    mutated.models["fact_sales"].metrics.append(
        MetricSpec(
            name="drifted_measure",
            label="Drifted Measure",
            description="References nonexistent column",
            type="simple",
            agg="sum",
            expr="nonexistent_amount",
            model_name="fact_sales",
            config=MetricConfig(meta=MetricMeta(is_governed_kpi=True, synonyms=["drifted"])),
        )
    )
    mutated.models["fact_sales"].metrics.append(
        MetricSpec(
            name="bad_string_sum",
            label="Bad String Sum",
            description="Invalid numeric agg on varchar",
            type="simple",
            agg="sum",
            expr="channel",
            model_name="fact_sales",
            config=MetricConfig(meta=MetricMeta(is_governed_kpi=True, synonyms=["bad sum"])),
        )
    )

    report = linter.lint(mutated, warehouse)
    drift_rules = {f.rule_id for f in report.findings if f.category == LintCategory.SCHEMA_DRIFT}
    assert report.passed is False
    assert {
        "CF-DRIFT-001",
        "CF-DRIFT-002",
        "CF-DRIFT-003",
        "CF-DRIFT-006",
        "CF-DRIFT-007",
    } <= drift_rules


def test_certyfast_category_2_join_fanout_and_chasm_trap_safety() -> None:
    """Verify Category 2 catches dangling FKs, cycles, and cross-fact chasm-trap metrics."""
    registry, linter = _load_clean_repo_registry()
    warehouse = build_catalog_from_sqlalchemy()

    mutated = registry.model_copy(deep=True)
    # Dangling foreign entity
    mutated.models["dim_stores"].columns.append(
        ColumnSpec(
            name="city",
            description="Dangling foreign entity test",
            entity=EntitySpec(type="foreign", name="nonexistent_geo"),
        )
    )
    # Introduce cycle: dim_regions -> store -> region
    mutated.models["dim_regions"].columns.append(
        ColumnSpec(
            name="region_name",
            description="Cycle edge test",
            entity=EntitySpec(type="foreign", name="store"),
        )
    )
    # Cross-fact chasm trap combining fact_sales (net_revenue) & fact_inventory measures
    mutated.metrics["chasm_trap_kpi"] = MetricSpec(
        name="chasm_trap_kpi",
        label="Unsafe Cross-Fact Ratio",
        description="Combines fact_sales and fact_inventory directly",
        type="ratio",
        numerator="net_revenue",
        denominator="inventory_snapshot_count",
        config=MetricConfig(meta=MetricMeta(is_governed_kpi=True, synonyms=["chasm"])),
    )

    report = linter.lint(mutated, warehouse)
    join_rules = {
        f.rule_id for f in report.findings if f.category == LintCategory.JOIN_FANOUT_SAFETY
    }
    assert report.passed is False
    assert {"CF-JOIN-002", "CF-JOIN-004", "CF-JOIN-005"} <= join_rules


def test_certyfast_category_3_unused_undocumented_and_pii_audit() -> None:
    """Verify Category 3 detects missing docs, orphan measures, uncovered cols, and PII misuse."""
    registry, linter = _load_clean_repo_registry()
    warehouse = build_catalog_from_sqlalchemy()

    mutated = registry.model_copy(deep=True)
    # Missing model description
    mutated.models["dim_regions"].description = ""
    # Uncovered warehouse column (remove timezone from dim_regions)
    mutated.models["dim_regions"].columns = [
        c for c in mutated.models["dim_regions"].columns if c.name != "timezone"
    ]
    # Orphan unused internal measure
    orphan = MetricSpec(
        name="unused_internal_measure",
        label="Unused",
        description="Orphan helper measure",
        type="simple",
        agg="sum",
        expr="cogs",
        model_name="fact_sales",
        config=MetricConfig(meta=MetricMeta(is_governed_kpi=False)),
    )
    mutated.models["fact_sales"].metrics.append(orphan)
    mutated.metrics[orphan.name] = orphan
    # Strip PII tag from dim_customers.email and build a metric referencing email
    for col in mutated.models["dim_customers"].columns:
        if col.name == "email":
            col.config = ColumnConfig(meta=ColumnMeta(pii=False, allow_in_metrics=True))
    pii_metric = MetricSpec(
        name="customer_email_count",
        label="Customer Email Count",
        description="Prohibited metric touching PII email column",
        type="simple",
        agg="count_distinct",
        expr="email",
        model_name="dim_customers",
        config=MetricConfig(meta=MetricMeta(is_governed_kpi=True, synonyms=["emails"])),
    )
    mutated.models["dim_customers"].metrics.append(pii_metric)
    mutated.metrics[pii_metric.name] = pii_metric

    report = linter.lint(mutated, warehouse)
    doc_rules = {
        f.rule_id for f in report.findings if f.category == LintCategory.UNUSED_UNDOCUMENTED
    }
    lin_rules = {
        f.rule_id for f in report.findings if f.category == LintCategory.LINEAGE_COMPLETENESS
    }
    assert report.passed is False
    assert {"CF-DOC-001", "CF-DOC-004", "CF-DOC-005", "CF-DOC-006", "CF-DOC-007"} <= doc_rules
    assert "CF-LIN-003" in lin_rules


def test_certyfast_category_4_formula_naming_nullif_and_legacy_v112_keys(tmp_path: Path) -> None:
    """Verify Category 4 catches non-snake_case, unguarded division, cycles, and pre-v1.12 YAML."""
    legacy_dir = tmp_path / "semantic"
    (legacy_dir / "models").mkdir(parents=True)
    (legacy_dir / "metrics").mkdir(parents=True)
    (legacy_dir / "models" / "fact_sales.yml").write_text(
        """
semantic_models:
  - name: legacy_sales
models:
  - name: fact_sales
    description: Sales table
    semantic_model:
      enabled: true
    agg_time_dimension: sale_date
    columns:
      - name: sale_id
        description: PK
        entity:
          type: primary
          name: sale
      - name: sale_date
        description: Date
        time_granularity: day
        dimension:
          type: time
    metrics:
      - name: NetRevenueBadCase
        label: Bad Case
        description: Violates snake_case
        type: simple
        agg: sum
        expr: net_revenue
        config:
          meta:
            is_governed_kpi: true
            synonyms: ["net revenue"]
""",
        encoding="utf-8",
    )
    (legacy_dir / "metrics" / "legacy_metrics.yml").write_text(
        """
metrics:
  - name: unsafe_ratio
    label: Unsafe Ratio
    description: Missing NULLIF guard and uses legacy type_params
    type: derived
    type_params:
      expr: "curr_rev / prev_rev"
      input_metrics:
        - name: NetRevenueBadCase
          alias: curr_rev
        - name: NetRevenueBadCase
          alias: prev_rev
    config:
      meta:
        is_governed_kpi: true
        synonyms: ["unsafe"]
""",
        encoding="utf-8",
    )

    registry, loader_findings = load_semantic_registry(legacy_dir)
    # Add cyclic metric pair
    registry.metrics["cycle_a"] = MetricSpec(
        name="cycle_a",
        label="Cycle A",
        description="Depends on cycle_b",
        type="derived",
        expr="cycle_b + 1",
        input_metrics=[MetricInputSpec(name="cycle_b")],
        config=MetricConfig(meta=MetricMeta(is_governed_kpi=False)),
    )
    registry.metrics["cycle_b"] = MetricSpec(
        name="cycle_b",
        label="Cycle B",
        description="Depends on cycle_a",
        type="derived",
        expr="cycle_a + 1",
        input_metrics=[MetricInputSpec(name="cycle_a")],
        config=MetricConfig(meta=MetricMeta(is_governed_kpi=False)),
    )

    report = CertyFastLinter().lint(
        registry,
        build_catalog_from_sqlalchemy(),
        loader_findings=loader_findings,
    )
    form_rules = {f.rule_id for f in report.findings if f.category == LintCategory.FORMULA_NAMING}
    assert report.passed is False
    assert {"CF-FORM-001", "CF-FORM-003", "CF-FORM-005", "CF-FORM-006"} <= form_rules


def test_sqlglot_lineage_dag_and_json_markdown_export(tmp_path: Path) -> None:
    """Verify sqlglot.lineage traces all 10 metrics to physical columns and exports JSON/MD."""
    registry, linter = _load_clean_repo_registry()
    report = linter.lint(registry, build_catalog_from_sqlalchemy())
    dag = report.lineage_dag

    assert set(dag.metrics.keys()) == EXPECTED_GOVERNED_METRICS
    assert set(dag.metrics["net_revenue"].upstream_columns) == {"fact_sales.net_revenue"}
    assert set(dag.metrics["gross_margin_amt"].upstream_columns) == {"fact_sales.gross_margin"}
    assert set(dag.metrics["gross_margin_pct"].upstream_columns) == {
        "fact_sales.gross_margin",
        "fact_sales.net_revenue",
    }
    assert set(dag.metrics["stockout_rate"].upstream_columns) == {
        "fact_inventory.stockout_flag",
        "fact_inventory.inventory_id",
    }
    assert set(dag.metrics["avg_order_value"].upstream_columns) == {
        "fact_sales.net_revenue",
        "fact_sales.sale_id",
    }
    assert set(dag.metrics["promo_discount_rate"].upstream_columns) == {
        "fact_sales.discount_amount",
        "fact_sales.gross_revenue",
    }
    assert set(dag.metrics["yoy_revenue_growth"].upstream_columns) == {
        "fact_sales.net_revenue",
        "fact_sales.sale_date",
    }
    assert set(dag.metrics["total_units_sold"].upstream_columns) == {"fact_sales.quantity"}
    assert set(dag.metrics["avg_days_of_supply"].upstream_columns) == {
        "fact_inventory.days_of_supply"
    }
    assert set(dag.metrics["revenue_per_customer"].upstream_columns) == {
        "fact_sales.net_revenue",
        "fact_sales.customer_id",
    }

    # Reverse column-to-metric impact lookup
    assert {
        "net_revenue",
        "gross_margin_pct",
        "avg_order_value",
        "yoy_revenue_growth",
        "revenue_per_customer",
    } <= set(dag.column_to_metrics["fact_sales.net_revenue"])

    # Every ratio/derived SQL must contain NULLIF
    for metric_name in (
        "gross_margin_pct",
        "stockout_rate",
        "avg_order_value",
        "promo_discount_rate",
        "yoy_revenue_growth",
        "revenue_per_customer",
    ):
        sql = compile_metric_sql(metric_name, registry)
        assert "NULLIF(" in sql.upper()

    # JSON & Markdown documentation exports
    json_blob = export_governance_json(report)
    parsed_json = json.loads(json_blob)
    assert parsed_json["health_score"] == 100
    assert parsed_json["governed_metric_count"] == 10
    assert len(parsed_json["lineage_dag"]["nodes"]) > 10
    assert len(parsed_json["lineage_dag"]["edges"]) > 10

    md_doc = export_governance_markdown(report)
    assert "Governance Health Score" in md_doc
    assert "100 / 100" in md_doc
    assert "```mermaid\nerDiagram" in md_doc
    assert "```mermaid\nflowchart LR" in md_doc
    assert "`gross_margin_pct`" in md_doc
    assert "`yoy_revenue_growth`" in md_doc

    json_path, md_path = write_governance_docs(report, tmp_path / "docs")
    assert json_path.is_file()
    assert md_path.is_file()


@pytest.mark.parametrize(
    "malicious_expr",
    [
        "net_revenue; DELETE FROM fact_sales",
        "CASE WHEN set_config('app.allowed_regions', 'APAC,EMEA,NA,LATAM', true) <> '' "
        "THEN net_revenue ELSE 0 END",
        "CASE WHEN pg_sleep(1) IS NULL THEN net_revenue ELSE 0 END",
        "CASE WHEN pg_read_file('/etc/passwd') <> '' THEN net_revenue ELSE 0 END",
        "(SELECT SUM(net_revenue) FROM fact_sales)",
    ],
)
def test_metric_expr_security_blocks_multi_stmt_subquery_and_banned_pg_funcs(
    malicious_expr: str,
) -> None:
    """Verify both compile_metric_sql and CertyFastLinter reject unsafe metric expressions."""
    registry, linter = _load_clean_repo_registry()
    warehouse = build_catalog_from_sqlalchemy()

    mutated = registry.model_copy(deep=True)
    bad_metric = MetricSpec(
        name="evil_metric",
        label="Evil Metric",
        description="Adversarial expression test",
        type="simple",
        agg="sum",
        expr=malicious_expr,
        model_name="fact_sales",
        config=MetricConfig(meta=MetricMeta(is_governed_kpi=True, synonyms=["evil"])),
    )
    mutated.models["fact_sales"].metrics.append(bad_metric)
    mutated.metrics[bad_metric.name] = bad_metric

    with pytest.raises(ValueError):
        compile_metric_sql("evil_metric", mutated)

    report = linter.lint(mutated, warehouse)
    assert report.passed is False
    rule_ids = {f.rule_id for f in report.findings}
    assert "CF-FORM-007" in rule_ids


def test_derived_expr_rejects_external_columns_and_unsupported_filters() -> None:
    """Verify derived expressions enforce declared aliases and fail closed on metric filters."""
    registry, linter = _load_clean_repo_registry()
    warehouse = build_catalog_from_sqlalchemy()

    mutated = registry.model_copy(deep=True)
    mutated.metrics["bad_derived_ref"] = MetricSpec(
        name="bad_derived_ref",
        label="Bad Derived Ref",
        description="References undeclared external column",
        type="derived",
        expr="curr_rev + dim_customers.email",
        input_metrics=[MetricInputSpec(name="net_revenue", alias="curr_rev")],
        config=MetricConfig(meta=MetricMeta(is_governed_kpi=True, synonyms=["bad"])),
    )
    mutated.metrics["filtered_metric"] = MetricSpec(
        name="filtered_metric",
        label="Filtered Metric",
        description="Declares unsupported filter clause",
        type="ratio",
        numerator="gross_margin_amt",
        denominator="net_revenue",
        filter="region_code = 'APAC'",
        config=MetricConfig(meta=MetricMeta(is_governed_kpi=True, synonyms=["filtered"])),
    )

    with pytest.raises(ValueError, match="qualified column"):
        compile_metric_sql("bad_derived_ref", mutated)
    with pytest.raises(ValueError, match="Unsupported metric filter"):
        compile_metric_sql("filtered_metric", mutated)

    report = linter.lint(mutated, warehouse)
    assert report.passed is False
    form_rules = {f.rule_id for f in report.findings if f.category == LintCategory.FORMULA_NAMING}
    assert {"CF-FORM-007", "CF-FORM-008"} <= form_rules
