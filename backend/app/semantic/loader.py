"""dbt MetricFlow v1.12+ YAML loader, AST metric compiler, and read-only catalog introspection.

Purpose:
    Parses declarative semantic YAML definitions, validates/compiles metric expressions via
    SQLGlot ASTs, and builds `WarehouseCatalog` snapshots from ORM metadata or live Postgres.

Responsibilities:
    - Loads `semantic/models/*.yml` and `semantic/metrics/*.yml` into `SemanticRegistry` while
      flagging legacy pre-v1.12 keys (`semantic_models`, `time_granularity`, `type_params`)
      and duplicate model/metric definitions.
    - Enforces AST allowlisting on metric expressions (single expression, no DDL/DML/subqueries
      or side-channel PostgreSQL functions like `set_config`, `pg_sleep`, `pg_read_file`).
    - Compiles `simple`, `ratio`, `derived` (with optional time-offset CTEs), and `cumulative`
      metrics into canonical PostgreSQL SQL.
    - Introspects `public` tables, primary keys, and foreign keys via `pg_catalog.pg_constraint`
      so least-privilege `sentinel_reader` observes all FK constraints accurately.

Dependencies:
    - `sqlglot`, `pyyaml`, `sqlalchemy`, `app.db.models.Base`, and `app.semantic.models`.

Integration:
    Used by `app.semantic.linter`, `app.semantic.indexer`, `app.api.semantic`, and unit/
    integration tests.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import sqlglot
import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlglot import exp

from app.db.models import Base
from app.semantic.models import (
    LintCategory,
    LintFinding,
    LintSeverity,
    MetricInputSpec,
    MetricSpec,
    SemanticModelSpec,
    SemanticRegistry,
    WarehouseCatalog,
    WarehouseColumnInfo,
    WarehouseForeignKey,
    WarehouseTableInfo,
)

_EXCLUDED_SYSTEM_TABLES = frozenset({"semantic_catalog_embeddings", "alembic_version"})
_PARTITION_TABLE_RE = re.compile(r"^fact_sales_20\d{2}_\d{2}$")
_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_OFFSET_WINDOW_RE = re.compile(
    r"^(?P<count>[1-9]\d*)\s+(?P<unit>day|days|week|weeks|month|months|quarter|quarters|year|years)$",
    re.IGNORECASE,
)
_BANNED_EXPR_NODES: tuple[type[exp.Expr], ...] = (
    exp.Block,
    exp.Command,
    exp.Select,
    exp.Union,
    exp.Subquery,
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Alter,
    exp.Create,
    exp.Copy,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Set,
    exp.SetItem,
    exp.Pragma,
    exp.LoadData,
)
_BANNED_PG_FUNCTIONS: frozenset[str] = frozenset(
    {
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "lo_import",
        "lo_export",
        "set_config",
        "current_setting",
        "query_to_xml",
    }
)


def _normalize_pg_type(raw_type: str) -> str:
    """Normalize PostgreSQL / SQLAlchemy column type names for SQLGlot schema typing."""
    lower = raw_type.strip().lower()
    if "timestamp" in lower or "datetime" in lower:
        return (
            "TIMESTAMPTZ"
            if ("time zone" in lower or "tz" in lower or "datetime" in lower)
            else "TIMESTAMP"
        )
    if lower == "date":
        return "DATE"
    if "bigint" in lower:
        return "BIGINT"
    if "int" in lower:
        return "INT"
    if "numeric" in lower or "decimal" in lower:
        return "NUMERIC"
    if "bool" in lower:
        return "BOOLEAN"
    if "character" in lower or "varchar" in lower or "string" in lower:
        return "VARCHAR"
    if "text" in lower:
        return "TEXT"
    if "json" in lower:
        return "JSONB"
    if "uuid" in lower:
        return "UUID"
    return raw_type.upper()


def _validate_ident(ident: str, label: str) -> str:
    """Ensure a SQL identifier contains only safe characters before AST construction."""
    if not _SAFE_IDENT_RE.fullmatch(ident):
        raise ValueError(f"Unsafe SQL identifier for {label}: {ident!r}")
    return ident


def _check_legacy_type_params(
    raw_metrics: object,
    rel_path: str,
    findings: list[LintFinding],
) -> None:
    """Emit CF-FORM-003 warnings for metrics still using the legacy `type_params` wrapper."""
    if not isinstance(raw_metrics, list):
        return
    for raw_metric in raw_metrics:
        if isinstance(raw_metric, dict) and "type_params" in raw_metric:
            metric_name = str(raw_metric.get("name") or "<unnamed>")
            findings.append(
                LintFinding(
                    category=LintCategory.FORMULA_NAMING,
                    severity=LintSeverity.WARNING,
                    rule_id="CF-FORM-003",
                    location=f"{rel_path}:{metric_name}",
                    message=(
                        "Deprecated 'type_params' wrapper detected; dbt MetricFlow v1.12+ "
                        "promotes numerator, denominator, expr, and input_metrics top-level."
                    ),
                    remediation="Promote type_params fields to top-level keys on the metric.",
                )
            )


def _detect_legacy_keys(
    raw_doc: dict[str, Any],
    rel_path: str,
    findings: list[LintFinding],
) -> None:
    """Detect deprecated pre-v1.12 MetricFlow YAML syntax keys without aborting parsing."""
    if "semantic_models" in raw_doc:
        findings.append(
            LintFinding(
                category=LintCategory.FORMULA_NAMING,
                severity=LintSeverity.WARNING,
                rule_id="CF-FORM-003",
                location=rel_path,
                message=(
                    "Top-level 'semantic_models' key is deprecated in dbt MetricFlow v1.12+; "
                    "nest 'semantic_model: {enabled: true}' under 'models'."
                ),
                remediation="Move top-level semantic_models into models[*].semantic_model.",
            )
        )

    for raw_model in raw_doc.get("models") or []:
        if not isinstance(raw_model, dict):
            continue
        model_name = str(raw_model.get("name") or "<unnamed>")
        for raw_col in raw_model.get("columns") or []:
            if not isinstance(raw_col, dict):
                continue
            col_name = str(raw_col.get("name") or "<unnamed>")
            if "time_granularity" in raw_col or (
                isinstance(raw_col.get("dimension"), dict)
                and "time_granularity" in raw_col["dimension"]
            ):
                findings.append(
                    LintFinding(
                        category=LintCategory.FORMULA_NAMING,
                        severity=LintSeverity.WARNING,
                        rule_id="CF-FORM-003",
                        location=f"{rel_path}:{model_name}.{col_name}",
                        message=(
                            "Deprecated 'time_granularity' key detected; dbt MetricFlow v1.12+ "
                            "requires column-level 'granularity'."
                        ),
                        remediation="Replace 'time_granularity' with column-level 'granularity'.",
                    )
                )
        _check_legacy_type_params(raw_model.get("metrics"), rel_path, findings)

    _check_legacy_type_params(raw_doc.get("metrics"), rel_path, findings)


def _normalize_legacy_metric_dict(raw_metric: dict[str, Any]) -> dict[str, Any]:
    """Promote legacy type_params fields so downstream validation rules still inspect the metric."""
    cleaned = dict(raw_metric)
    legacy_params = cleaned.pop("type_params", None)
    if isinstance(legacy_params, dict):
        for key in ("numerator", "denominator", "expr", "input_metrics", "input_metric"):
            if key in legacy_params and key not in cleaned:
                cleaned[key] = legacy_params[key]
    return cleaned


def _normalize_legacy_column_dict(raw_col: dict[str, Any]) -> dict[str, Any]:
    """Strip legacy time_granularity keys after recording findings so Pydantic parses cleanly."""
    cleaned = dict(raw_col)
    if "time_granularity" in cleaned:
        legacy_gran = cleaned.pop("time_granularity")
        cleaned.setdefault("granularity", legacy_gran)
    if isinstance(cleaned.get("dimension"), dict):
        dim_copy = dict(cleaned["dimension"])
        if "time_granularity" in dim_copy:
            legacy_gran = dim_copy.pop("time_granularity")
            cleaned.setdefault("granularity", legacy_gran)
        cleaned["dimension"] = dim_copy
    return cleaned


def _register_metric(
    metric_spec: MetricSpec,
    rel_path: str,
    metrics: dict[str, MetricSpec],
    findings: list[LintFinding],
) -> None:
    """Register a parsed metric or record a duplicate-definition error."""
    if metric_spec.name in metrics:
        findings.append(
            LintFinding(
                category=LintCategory.FORMULA_NAMING,
                severity=LintSeverity.ERROR,
                rule_id="CF-FORM-002",
                location=f"{rel_path}:{metric_spec.name}",
                message=f"Duplicate metric definition '{metric_spec.name}'.",
                remediation="Ensure every metric name is globally unique.",
            )
        )
    else:
        metrics[metric_spec.name] = metric_spec


def load_semantic_registry(semantic_dir: Path) -> tuple[SemanticRegistry, list[LintFinding]]:
    """Load dbt MetricFlow v1.12+ YAML specifications under `semantic_dir`."""
    models: dict[str, SemanticModelSpec] = {}
    metrics: dict[str, MetricSpec] = {}
    findings: list[LintFinding] = []

    yaml_files = sorted(
        p for p in semantic_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".yml", ".yaml"}
    )

    for yaml_path in yaml_files:
        rel_path = yaml_path.relative_to(semantic_dir).as_posix()
        raw_content = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        if not isinstance(raw_content, dict):
            continue

        _detect_legacy_keys(raw_content, rel_path, findings)

        for raw_model in raw_content.get("models") or []:
            if not isinstance(raw_model, dict):
                continue
            model_dict = dict(raw_model)
            model_dict["columns"] = [
                _normalize_legacy_column_dict(col)
                for col in (model_dict.get("columns") or [])
                if isinstance(col, dict)
            ]
            raw_model_metrics = [
                _normalize_legacy_metric_dict(m)
                for m in (model_dict.get("metrics") or [])
                if isinstance(m, dict)
            ]
            model_name = str(model_dict.get("name") or "")
            for m_dict in raw_model_metrics:
                m_dict.setdefault("model_name", model_name)
                m_dict.setdefault("source_file", rel_path)
            model_dict["metrics"] = raw_model_metrics
            model_dict["source_file"] = rel_path

            model_spec = SemanticModelSpec.model_validate(model_dict)
            if model_spec.name in models:
                findings.append(
                    LintFinding(
                        category=LintCategory.FORMULA_NAMING,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-FORM-002",
                        location=f"{rel_path}:{model_spec.name}",
                        message=f"Duplicate semantic model definition '{model_spec.name}'.",
                        remediation="Keep a single canonical YAML definition per warehouse model.",
                    )
                )
            else:
                models[model_spec.name] = model_spec

            for metric_spec in model_spec.metrics:
                _register_metric(metric_spec, rel_path, metrics, findings)

        for raw_metric in raw_content.get("metrics") or []:
            if not isinstance(raw_metric, dict):
                continue
            metric_dict = _normalize_legacy_metric_dict(raw_metric)
            metric_dict.setdefault("source_file", rel_path)
            metric_spec = MetricSpec.model_validate(metric_dict)
            _register_metric(metric_spec, rel_path, metrics, findings)

    return SemanticRegistry(models=models, metrics=metrics), findings


def validate_metric_expr_ast(raw_expr: str) -> exp.Expr:
    """Validate metric expr AST against multi-statement, DDL/DML, subquery, and PG side channels."""
    if not raw_expr or not raw_expr.strip():
        raise ValueError("Metric expression cannot be empty")
    stmts = sqlglot.parse(raw_expr, read="postgres")
    if len(stmts) != 1 or stmts[0] is None:
        raise ValueError(
            f"Metric expression must parse to exactly 1 SQL expression (got {len(stmts)})"
        )
    expr_ast = stmts[0]
    for node in expr_ast.walk():
        if isinstance(node, _BANNED_EXPR_NODES):
            raise ValueError(
                f"Prohibited SQL AST node '{type(node).__name__}' in metric expression"
            )
        if isinstance(node, (exp.Anonymous, exp.Func)):
            fn_name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if fn_name in _BANNED_PG_FUNCTIONS:
                raise ValueError(f"Prohibited PostgreSQL function '{fn_name}' in metric expression")
    return expr_ast


def find_unsupported_metric_filter(metric: MetricSpec) -> str | None:
    """Return description of any unsupported filter clause present on a metric specification."""
    if metric.filter and metric.filter.strip():
        return f"metric '{metric.name}' declares unsupported filter"
    if (
        isinstance(metric.numerator, MetricInputSpec)
        and metric.numerator.filter
        and metric.numerator.filter.strip()
    ):
        return f"metric '{metric.name}' numerator declares unsupported filter"
    if (
        isinstance(metric.denominator, MetricInputSpec)
        and metric.denominator.filter
        and metric.denominator.filter.strip()
    ):
        return f"metric '{metric.name}' denominator declares unsupported filter"
    if (
        isinstance(metric.input_metric, MetricInputSpec)
        and metric.input_metric.filter
        and metric.input_metric.filter.strip()
    ):
        return f"metric '{metric.name}' input_metric declares unsupported filter"
    for inp in metric.input_metrics:
        if inp.filter and inp.filter.strip():
            return f"metric '{metric.name}' input '{inp.name}' declares unsupported filter"
    return None


def _qualify_expr_ast(raw_expr: str, model_name: str) -> exp.Expr:
    """Parse, security-validate, and qualify bare column identifiers with `model_name`."""
    safe_model = _validate_ident(model_name, "model")
    parsed = validate_metric_expr_ast(raw_expr)

    def _add_table(node: exp.Expr) -> exp.Expr:
        if isinstance(node, exp.Column):
            if node.table and node.table != safe_model:
                raise ValueError(
                    f"Measure expression on '{safe_model}' cannot reference external table "
                    f"'{node.table}.{node.name}'"
                )
            return exp.column(node.name, table=safe_model)
        return node

    return parsed.transform(_add_table)


def _compile_simple_agg_ast(metric: MetricSpec) -> tuple[str, exp.Expr]:
    """Return `(model_name, agg_ast)` for a `type: simple` metric."""
    if metric.type != "simple":
        raise ValueError(f"Metric '{metric.name}' is type '{metric.type}', expected 'simple'")
    if not metric.model_name:
        raise ValueError(f"Simple metric '{metric.name}' is missing its owning model_name")
    model_name = _validate_ident(metric.model_name, "model")
    inner_ast = _qualify_expr_ast(metric.expr or metric.name, model_name)

    if metric.agg == "sum":
        return model_name, exp.Sum(this=inner_ast)
    if metric.agg == "average":
        return model_name, exp.Avg(this=inner_ast)
    if metric.agg == "count":
        return model_name, exp.Count(this=inner_ast)
    if metric.agg == "count_distinct":
        return model_name, exp.Count(this=exp.Distinct(expressions=[inner_ast]))
    if metric.agg == "min":
        return model_name, exp.Min(this=inner_ast)
    if metric.agg == "max":
        return model_name, exp.Max(this=inner_ast)
    raise ValueError(f"Simple metric '{metric.name}' has unsupported agg '{metric.agg}'")


def _resolve_metric_models(
    metric_name: str,
    registry: SemanticRegistry,
    visited: set[str] | None = None,
) -> set[str]:
    """Return all physical model table names required by `metric_name`."""
    seen = set() if visited is None else set(visited)
    if metric_name in seen:
        raise ValueError(f"Cyclic metric dependency involving '{metric_name}'")
    seen.add(metric_name)

    metric = registry.metrics.get(metric_name)
    if metric is None:
        raise ValueError(f"Unknown metric reference '{metric_name}'")

    if metric.type == "simple":
        return {metric.model_name} if metric.model_name else set()
    if metric.type == "ratio":
        num_name = metric.numerator_name()
        den_name = metric.denominator_name()
        if not num_name or not den_name:
            raise ValueError(f"Ratio metric '{metric.name}' requires numerator and denominator")
        return _resolve_metric_models(num_name, registry, seen) | _resolve_metric_models(
            den_name, registry, seen
        )
    if metric.type == "derived":
        out: set[str] = set()
        for inp in metric.input_metrics:
            out |= _resolve_metric_models(inp.name, registry, seen)
        return out
    if metric.type == "cumulative":
        base_name = metric.input_metric_name()
        if not base_name:
            raise ValueError(f"Cumulative metric '{metric.name}' requires input_metric")
        return _resolve_metric_models(base_name, registry, seen)
    raise ValueError(f"Unsupported metric type '{metric.type}'")


def _parse_offset_interval_ast(offset_window: str) -> exp.Interval:
    """Validate and construct a PostgreSQL INTERVAL AST node from an offset_window string."""
    match = _OFFSET_WINDOW_RE.fullmatch(offset_window.strip())
    if not match:
        raise ValueError(f"Unsupported or unsafe offset_window: {offset_window!r}")
    count = match.group("count")
    unit = match.group("unit").lower()
    return exp.Interval(
        this=exp.Literal.string(f"{count} {unit}"),
    )


def _month_period_ast(model_name: str, time_col: str) -> exp.Cast:
    """Build `CAST(DATE_TRUNC('month', model.time_col) AS DATE)` as a SQLGlot AST."""
    safe_model = _validate_ident(model_name, "model")
    safe_col = _validate_ident(time_col, "time_column")
    date_trunc = exp.Anonymous(
        this="DATE_TRUNC",
        expressions=[exp.Literal.string("month"), exp.column(safe_col, table=safe_model)],
    )
    return exp.cast(date_trunc, exp.DataType.build("DATE", dialect="postgres"))


def _compile_ratio_metric_sql(
    metric: MetricSpec,
    safe_metric_name: str,
    registry: SemanticRegistry,
) -> str:
    """Compile a `type: ratio` metric with NULLIF(..., 0) division protection."""
    num_name = metric.numerator_name()
    den_name = metric.denominator_name()
    if not num_name or not den_name:
        raise ValueError(f"Ratio metric '{metric.name}' requires numerator and denominator")
    num_metric = registry.metrics.get(num_name)
    den_metric = registry.metrics.get(den_name)
    if num_metric is None or den_metric is None:
        raise ValueError(
            f"Ratio metric '{metric.name}' references missing metric(s): "
            f"numerator={num_name!r}, denominator={den_name!r}"
        )
    num_model, num_agg = _compile_simple_agg_ast(num_metric)
    den_model, den_agg = _compile_simple_agg_ast(den_metric)
    if num_model != den_model:
        raise ValueError(
            f"Ratio metric '{metric.name}' spans distinct models ({num_model}, {den_model}); "
            "cross-fact ratios require grain-separated CTE compilation."
        )
    numeric_type = exp.DataType.build("NUMERIC", dialect="postgres")
    safe_num = exp.cast(num_agg, numeric_type)
    safe_den = exp.Nullif(
        this=exp.cast(den_agg, numeric_type),
        expression=exp.Literal.number(0),
    )
    ratio_ast: exp.Expr = exp.Div(this=safe_num, expression=safe_den)
    multiplier = metric.config.meta.multiplier
    if multiplier != 1.0:
        ratio_ast = exp.Mul(
            this=exp.Paren(this=ratio_ast),
            expression=exp.Literal.number(multiplier),
        )
    query = exp.select(exp.alias_(ratio_ast, safe_metric_name)).from_(exp.table_(num_model))
    return query.sql(dialect="postgres")


def _compile_derived_metric_sql(
    metric: MetricSpec,
    safe_metric_name: str,
    registry: SemanticRegistry,
) -> str:
    """Compile a `type: derived` metric (supporting optional monthly `offset_window` joins)."""
    if not metric.expr:
        raise ValueError(f"Derived metric '{metric.name}' requires an 'expr' formula")
    if not metric.input_metrics:
        raise ValueError(f"Derived metric '{metric.name}' requires non-empty 'input_metrics'")

    source_models = _resolve_metric_models(metric.name, registry)
    if len(source_models) != 1:
        raise ValueError(
            f"Derived metric '{metric.name}' spans {len(source_models)} models "
            f"({sorted(source_models)}); expected single-fact grain."
        )
    model_name = _validate_ident(next(iter(source_models)), "model")
    model_spec = registry.models.get(model_name)
    if model_spec is None:
        raise ValueError(f"Model '{model_name}' not found for derived metric '{metric.name}'")

    derived_expr_ast = validate_metric_expr_ast(metric.expr)
    allowed_aliases = {
        _validate_ident(inp.alias or inp.name, "metric_alias") for inp in metric.input_metrics
    }
    for col_node in derived_expr_ast.find_all(exp.Column):
        if col_node.table:
            raise ValueError(
                f"Derived metric '{metric.name}' expression cannot reference qualified "
                f"column '{col_node.table}.{col_node.name}'"
            )
        if col_node.name not in allowed_aliases:
            raise ValueError(
                f"Derived metric '{metric.name}' expression references undeclared identifier "
                f"'{col_node.name}'; expected one of {sorted(allowed_aliases)}"
            )

    has_offset = any(inp.offset_window for inp in metric.input_metrics)
    base_agg_asts: dict[str, exp.Expr] = {}
    for inp in metric.input_metrics:
        base_metric = registry.metrics.get(inp.name)
        if base_metric is None:
            raise ValueError(
                f"Derived metric '{metric.name}' references unknown input metric '{inp.name}'"
            )
        _, agg_ast = _compile_simple_agg_ast(base_metric)
        base_agg_asts[base_metric.name] = agg_ast

    if not has_offset:
        cte_selects: list[exp.Expr] = [
            exp.alias_(
                base_agg_asts[inp.name].copy(),
                _validate_ident(inp.alias or inp.name, "metric_alias"),
            )
            for inp in metric.input_metrics
        ]
        inputs_cte = exp.select(*cte_selects).from_(exp.table_(model_name))
        query = (
            exp.select(exp.alias_(exp.Paren(this=derived_expr_ast), safe_metric_name))
            .from_(exp.table_("metric_inputs"))
            .with_("metric_inputs", as_=inputs_cte)
        )
        return query.sql(dialect="postgres")

    time_col = model_spec.agg_time_dimension
    if not time_col:
        raise ValueError(
            f"Derived offset metric '{metric.name}' needs agg_time_dimension on '{model_name}'"
        )

    period_ast = _month_period_ast(model_name, time_col)
    base_selects: list[exp.Expr] = [exp.alias_(period_ast.copy(), "metric_period")]
    for m_name, agg_ast in base_agg_asts.items():
        base_selects.append(exp.alias_(agg_ast.copy(), _validate_ident(m_name, "metric")))
    base_cte = exp.select(*base_selects).from_(exp.table_(model_name)).group_by(period_ast.copy())

    offset_selects: list[exp.Expr] = [exp.column("metric_period", table="curr")]
    offset_cte = exp.select().from_(exp.table_("metric_base").as_("curr"))
    offset_idx = 0
    for inp in metric.input_metrics:
        target_alias = _validate_ident(inp.alias or inp.name, "metric_alias")
        src_col = _validate_ident(inp.name, "metric")
        if not inp.offset_window:
            offset_selects.append(exp.alias_(exp.column(src_col, table="curr"), target_alias))
        else:
            offset_idx += 1
            prev_alias = f"prev_{offset_idx}"
            interval_ast = _parse_offset_interval_ast(inp.offset_window)
            shifted_date = exp.cast(
                exp.Sub(
                    this=exp.column("metric_period", table="curr"),
                    expression=interval_ast,
                ),
                exp.DataType.build("DATE", dialect="postgres"),
            )
            offset_selects.append(exp.alias_(exp.column(src_col, table=prev_alias), target_alias))
            offset_cte = offset_cte.join(
                exp.table_("metric_base").as_(prev_alias),
                on=exp.EQ(
                    this=exp.column("metric_period", table=prev_alias),
                    expression=shifted_date,
                ),
                join_type="LEFT",
            )
    offset_cte = offset_cte.select(*offset_selects)

    query = (
        exp.select(
            exp.column("metric_period"),
            exp.alias_(exp.Paren(this=derived_expr_ast), safe_metric_name),
        )
        .from_(exp.table_("metric_offset"))
        .with_("metric_base", as_=base_cte)
        .with_("metric_offset", as_=offset_cte)
    )
    return query.sql(dialect="postgres")


def _compile_cumulative_metric_sql(
    metric: MetricSpec,
    safe_metric_name: str,
    registry: SemanticRegistry,
) -> str:
    """Compile a `type: cumulative` metric using a running window sum over `metric_period`."""
    base_name = metric.input_metric_name()
    if not base_name or base_name not in registry.metrics:
        raise ValueError(f"Cumulative metric '{metric.name}' requires valid input_metric")
    safe_base = _validate_ident(base_name, "metric")
    model_name, agg_ast = _compile_simple_agg_ast(registry.metrics[base_name])
    model_spec = registry.models[model_name]
    time_col = model_spec.agg_time_dimension
    if not time_col:
        raise ValueError(
            f"Cumulative metric '{metric.name}' requires agg_time_dimension on '{model_name}'"
        )
    period_ast = _month_period_ast(model_name, time_col)
    base_cte = (
        exp.select(
            exp.alias_(period_ast.copy(), "metric_period"),
            exp.alias_(agg_ast, safe_base),
        )
        .from_(exp.table_(model_name))
        .group_by(period_ast.copy())
    )
    cum_window = exp.Window(
        this=exp.Sum(this=exp.column(safe_base)),
        order=exp.Order(expressions=[exp.Ordered(this=exp.column("metric_period"))]),
    )
    query = (
        exp.select(
            exp.column("metric_period"),
            exp.alias_(cum_window, safe_metric_name),
        )
        .from_(exp.table_("metric_base"))
        .with_("metric_base", as_=base_cte)
    )
    return query.sql(dialect="postgres")


def compile_metric_sql(metric_name: str, registry: SemanticRegistry) -> str:
    """Compile a dbt MetricFlow v1.12+ metric into canonical PostgreSQL SQL via SQLGlot AST."""
    metric = registry.metrics.get(metric_name)
    if metric is None:
        raise ValueError(f"Metric '{metric_name}' not found in semantic registry")
    if filter_err := find_unsupported_metric_filter(metric):
        raise ValueError(f"Unsupported metric filter clause: {filter_err}")
    safe_metric_name = _validate_ident(metric.name, "metric")

    if metric.type == "simple":
        model_name, agg_ast = _compile_simple_agg_ast(metric)
        query = exp.select(exp.alias_(agg_ast, safe_metric_name)).from_(exp.table_(model_name))
        return query.sql(dialect="postgres")
    if metric.type == "ratio":
        return _compile_ratio_metric_sql(metric, safe_metric_name, registry)
    if metric.type == "derived":
        return _compile_derived_metric_sql(metric, safe_metric_name, registry)
    if metric.type == "cumulative":
        return _compile_cumulative_metric_sql(metric, safe_metric_name, registry)
    raise ValueError(f"Unsupported metric type '{metric.type}'")


def build_catalog_from_sqlalchemy() -> WarehouseCatalog:
    """Build a WarehouseCatalog directly from SQLAlchemy ORM metadata (no DB required)."""
    tables: dict[str, WarehouseTableInfo] = {}
    foreign_keys: list[WarehouseForeignKey] = []

    for table in Base.metadata.tables.values():
        if table.schema is not None:
            continue
        if table.name in _EXCLUDED_SYSTEM_TABLES or _PARTITION_TABLE_RE.match(table.name):
            continue
        cols: dict[str, WarehouseColumnInfo] = {}
        for col in table.columns:
            cols[col.name] = WarehouseColumnInfo(
                name=col.name,
                data_type=_normalize_pg_type(str(col.type)),
                nullable=bool(col.nullable),
                is_primary_key=bool(col.primary_key),
            )
            for fk in col.foreign_keys:
                foreign_keys.append(
                    WarehouseForeignKey(
                        table_name=table.name,
                        column_name=col.name,
                        referenced_table=fk.column.table.name,
                        referenced_column=fk.column.name,
                    )
                )
        tables[table.name] = WarehouseTableInfo(name=table.name, columns=cols)

    return WarehouseCatalog(tables=tables, foreign_keys=foreign_keys)


async def introspect_postgres_catalog(engine: AsyncEngine) -> WarehouseCatalog:
    """Introspect live PostgreSQL public schema tables, PKs, and FKs using read-only queries.

    Uses `pg_catalog.pg_constraint` rather than `information_schema.constraint_column_usage`
    so least-privilege role `sentinel_reader` observes all foreign key constraints accurately.
    """
    col_query = text(
        """
        SELECT table_name, column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
        """
    )
    pk_query = text(
        """
        SELECT conrelid::regclass::text AS table_name, a.attname AS column_name
        FROM pg_catalog.pg_constraint con
        JOIN pg_catalog.pg_attribute a
            ON a.attrelid = con.conrelid AND a.attnum = ANY(con.conkey)
        WHERE con.contype = 'p'
          AND con.connamespace = 'public'::regnamespace
        """
    )
    fk_query = text(
        """
        SELECT
            conrelid::regclass::text AS table_name,
            a.attname AS column_name,
            confrelid::regclass::text AS referenced_table,
            af.attname AS referenced_column
        FROM pg_catalog.pg_constraint con
        JOIN pg_catalog.pg_attribute a
            ON a.attrelid = con.conrelid AND a.attnum = ANY(con.conkey)
        JOIN pg_catalog.pg_attribute af
            ON af.attrelid = con.confrelid AND af.attnum = ANY(con.confkey)
        WHERE con.contype = 'f'
          AND con.connamespace = 'public'::regnamespace
        ORDER BY 1, 2
        """
    )

    tables: dict[str, WarehouseTableInfo] = {}
    pk_pairs: set[tuple[str, str]] = set()
    foreign_keys: list[WarehouseForeignKey] = []

    async with engine.connect() as conn:
        for tbl_name, col_name in (await conn.execute(pk_query)).all():
            clean_tbl = str(tbl_name).removeprefix("public.")
            pk_pairs.add((clean_tbl, str(col_name)))

        for tbl_name, col_name, data_type, is_nullable in (await conn.execute(col_query)).all():
            tbl = str(tbl_name)
            if tbl in _EXCLUDED_SYSTEM_TABLES or _PARTITION_TABLE_RE.match(tbl):
                continue
            table_info = tables.setdefault(tbl, WarehouseTableInfo(name=tbl))
            col = str(col_name)
            table_info.columns[col] = WarehouseColumnInfo(
                name=col,
                data_type=_normalize_pg_type(str(data_type)),
                nullable=(str(is_nullable).upper() == "YES"),
                is_primary_key=((tbl, col) in pk_pairs),
            )

        for tbl_name, col_name, ref_tbl, ref_col in (await conn.execute(fk_query)).all():
            clean_tbl = str(tbl_name).removeprefix("public.")
            clean_ref = str(ref_tbl).removeprefix("public.")
            if clean_tbl in _EXCLUDED_SYSTEM_TABLES or _PARTITION_TABLE_RE.match(clean_tbl):
                continue
            foreign_keys.append(
                WarehouseForeignKey(
                    table_name=clean_tbl,
                    column_name=str(col_name),
                    referenced_table=clean_ref,
                    referenced_column=str(ref_col),
                )
            )

    return WarehouseCatalog(tables=tables, foreign_keys=foreign_keys)
