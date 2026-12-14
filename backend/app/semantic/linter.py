"""CertyFAST Governance Linter, sqlglot.lineage DAG builder, and JSON/Markdown docs exporter.

Purpose:
    Validates SentinelBI's dbt MetricFlow v1.12+ semantic layer against the live or ORM
    PostgreSQL catalog across five governance categories and traces column-level lineage.

Responsibilities:
    - Runs Category 1 (Schema Drift), Category 2 (Join & Fan-Out / Chasm-Trap Safety),
      Category 3 (Unused/Undocumented & PII Audit), Category 4 (Formula & Naming, NULLIF),
      and Category 5 (sqlglot.lineage Completeness & PII Lineage).
    - Computes deterministic 0-100 CertyFAST health scores (20 pts per category).
    - Exports `GovernanceReport` artifacts as canonical JSON or Markdown with Mermaid diagrams.

Dependencies:
    - `sqlglot`, `app.semantic.loader`, `app.semantic.models`, and `app.db.session`.

Integration:
    Invoked by `app.api.semantic`, `app.semantic.indexer`, CLI `python -m app.semantic.linter`,
    and unit/integration test suites.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

import sqlglot
from sqlglot import exp, lineage
from sqlglot.optimizer.qualify import qualify
from sqlglot.schema import ensure_schema

from app.core.config import get_settings
from app.db.session import create_reader_engine
from app.semantic.loader import (
    build_catalog_from_sqlalchemy,
    compile_metric_sql,
    find_unsupported_metric_filter,
    introspect_postgres_catalog,
    load_semantic_registry,
    validate_metric_expr_ast,
)
from app.semantic.models import (
    CategoryScore,
    GovernanceReport,
    LineageDAG,
    LineageEdge,
    LineageNode,
    LintCategory,
    LintFinding,
    LintSeverity,
    MetricLineage,
    MetricSpec,
    SemanticModelSpec,
    SemanticRegistry,
    WarehouseCatalog,
)

logger = logging.getLogger("sentinelbi.semantic.linter")

_SNAKE_CASE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_TEMPORAL_TYPES = frozenset({"DATE", "TIMESTAMP", "TIMESTAMPTZ"})
_NUMERIC_TYPES = frozenset({"INT", "BIGINT", "NUMERIC", "DOUBLE", "REAL", "FLOAT"})
_KNOWN_PII_COLUMNS: frozenset[tuple[str, str]] = frozenset(
    {
        ("dim_customers", "full_name"),
        ("dim_customers", "email"),
        ("dim_customers", "phone_number"),
    }
)
_CATEGORY_ORDER: tuple[LintCategory, ...] = (
    LintCategory.SCHEMA_DRIFT,
    LintCategory.JOIN_FANOUT_SAFETY,
    LintCategory.UNUSED_UNDOCUMENTED,
    LintCategory.FORMULA_NAMING,
    LintCategory.LINEAGE_COMPLETENESS,
)


def _is_zero_literal(node: exp.Expr) -> bool:
    """Return True if a SQLGlot expression represents numeric literal 0 or 0.0."""
    if isinstance(node, exp.Literal) and node.is_number:
        try:
            return float(node.this) == 0.0
        except ValueError:
            return False
    return False


def _is_nullif_zero_guarded(divisor: exp.Expr) -> bool:
    """Verify whether a division denominator is safely wrapped in NULLIF(..., 0)."""
    inner = divisor
    while isinstance(inner, exp.Paren):
        inner = inner.this
    if isinstance(inner, exp.Cast):
        inner = inner.this
    if isinstance(inner, exp.Nullif):
        return _is_zero_literal(inner.expression)
    return False


def _has_cycle(graph: dict[str, set[str]]) -> list[str] | None:
    """Detect a directed cycle using DFS and return the cycle path if present."""
    state: dict[str, int] = {}
    stack: list[str] = []

    def _dfs(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, set())):
            nxt_state = state.get(nxt, 0)
            if nxt_state == 1:
                idx = stack.index(nxt)
                return [*stack[idx:], nxt]
            if nxt_state == 0:
                found = _dfs(nxt)
                if found is not None:
                    return found
        stack.pop()
        state[node] = 2
        return None

    for start in sorted(graph):
        if state.get(start, 0) == 0:
            cycle = _dfs(start)
            if cycle is not None:
                return cycle
    return None


def _referenced_metric_names(metric: MetricSpec) -> list[str]:
    """Return direct metric dependencies declared on a composite metric."""
    refs: list[str] = []
    if metric.type == "ratio":
        if num := metric.numerator_name():
            refs.append(num)
        if den := metric.denominator_name():
            refs.append(den)
    elif metric.type == "derived":
        refs.extend(inp.name for inp in metric.input_metrics)
    elif metric.type == "cumulative":
        if base := metric.input_metric_name():
            refs.append(base)
    return refs


def _collect_metric_source_models(
    metric_name: str,
    registry: SemanticRegistry,
    visited: set[str] | None = None,
) -> set[str]:
    """Collect all owning semantic model tables referenced transitively by a metric."""
    seen = set() if visited is None else set(visited)
    if metric_name in seen:
        return set()
    seen.add(metric_name)
    metric = registry.metrics.get(metric_name)
    if metric is None:
        return set()
    if metric.type == "simple":
        return {metric.model_name} if metric.model_name else set()
    models: set[str] = set()
    for dep in _referenced_metric_names(metric):
        models |= _collect_metric_source_models(dep, registry, seen)
    return models


class CertyFastLinter:
    """Five-category deterministic semantic governance linter and sqlglot.lineage DAG builder."""

    def lint(
        self,
        registry: SemanticRegistry,
        warehouse: WarehouseCatalog,
        loader_findings: Sequence[LintFinding] = (),
    ) -> GovernanceReport:
        """Run all 5 CertyFAST validation categories and build the column-to-metric LineageDAG."""
        findings: list[LintFinding] = list(loader_findings)
        pii_columns = self._collect_pii_columns(registry)

        # Category 1: Schema Drift Detection
        self._check_schema_drift(registry, warehouse, findings)

        # Category 2: Join & Fan-Out Safety
        entity_edges = self._check_join_fanout_safety(registry, warehouse, findings)

        # Category 3: Unused & Undocumented Field Audits
        self._check_unused_and_undocumented(registry, warehouse, pii_columns, findings)

        # Category 4: Formula & Naming Standardization
        self._check_formula_and_naming(registry, findings)

        # Category 5: Column-Level Lineage Completeness & DAG Generation
        lineage_dag = self._build_lineage_and_check(registry, warehouse, pii_columns, findings)

        categories: list[CategoryScore] = []
        total_errors = 0
        total_warnings = 0
        total_infos = 0
        for cat in _CATEGORY_ORDER:
            cat_findings = [f for f in findings if f.category == cat]
            err_n = sum(1 for f in cat_findings if f.severity == LintSeverity.ERROR)
            warn_n = sum(1 for f in cat_findings if f.severity == LintSeverity.WARNING)
            info_n = sum(1 for f in cat_findings if f.severity == LintSeverity.INFO)
            score = max(0, 20 - (10 * err_n) - (4 * warn_n))
            categories.append(
                CategoryScore(
                    category=cat,
                    score=score,
                    max_score=20,
                    error_count=err_n,
                    warning_count=warn_n,
                    info_count=info_n,
                )
            )
            total_errors += err_n
            total_warnings += warn_n
            total_infos += info_n

        health_score = sum(c.score for c in categories)
        return GovernanceReport(
            health_score=health_score,
            max_score=100,
            passed=(total_errors == 0),
            error_count=total_errors,
            warning_count=total_warnings,
            info_count=total_infos,
            model_count=len(registry.models),
            measure_count=len(registry.measures),
            governed_metric_count=len(registry.governed_metrics),
            categories=categories,
            findings=findings,
            lineage_dag=lineage_dag,
            entity_edges=entity_edges,
        )

    def _collect_pii_columns(self, registry: SemanticRegistry) -> set[tuple[str, str]]:
        """Collect both known warehouse PII columns and any YAML-annotated PII columns."""
        pii = set(_KNOWN_PII_COLUMNS)
        for model in registry.models.values():
            for col in model.columns:
                if col.config.meta.pii or not col.config.meta.allow_in_metrics:
                    pii.add((model.name, col.name))
        return pii

    def _check_schema_drift(
        self,
        registry: SemanticRegistry,
        warehouse: WarehouseCatalog,
        findings: list[LintFinding],
    ) -> None:
        """Category 1: Validate every YAML model, column, time dim, and measure expr vs catalog."""
        for model in registry.models.values():
            table_info = warehouse.tables.get(model.name)
            if table_info is None:
                findings.append(
                    LintFinding(
                        category=LintCategory.SCHEMA_DRIFT,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-DRIFT-001",
                        location=model.name,
                        message=f"Model '{model.name}' does not exist in warehouse catalog.",
                        remediation="Align model name with an existing PostgreSQL table.",
                    )
                )
                continue

            time_dims: set[str] = set()
            for col in model.columns:
                col_info = table_info.columns.get(col.name)
                if col_info is None:
                    findings.append(
                        LintFinding(
                            category=LintCategory.SCHEMA_DRIFT,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-DRIFT-002",
                            location=f"{model.name}.{col.name}",
                            message=(
                                f"Column '{col.name}' declared on semantic model '{model.name}' "
                                "does not exist in PostgreSQL."
                            ),
                            remediation="Remove drifted column or apply schema migration first.",
                        )
                    )
                    continue

                if col.dimension and col.dimension.type == "time":
                    dim_name = col.dimension.name or col.name
                    time_dims.add(dim_name)
                    time_dims.add(col.name)
                    if col.granularity is None:
                        findings.append(
                            LintFinding(
                                category=LintCategory.SCHEMA_DRIFT,
                                severity=LintSeverity.ERROR,
                                rule_id="CF-DRIFT-003",
                                location=f"{model.name}.{col.name}",
                                message=(
                                    f"Time dimension '{model.name}.{col.name}' is missing "
                                    "column-level 'granularity' (required in dbt v1.12+)."
                                ),
                                remediation="Declare 'granularity: day' on the time column.",
                            )
                        )
                    if col_info.data_type not in _TEMPORAL_TYPES:
                        findings.append(
                            LintFinding(
                                category=LintCategory.SCHEMA_DRIFT,
                                severity=LintSeverity.ERROR,
                                rule_id="CF-DRIFT-003",
                                location=f"{model.name}.{col.name}",
                                message=(
                                    f"Time dimension '{model.name}.{col.name}' maps to "
                                    f"non-temporal column type '{col_info.data_type}'."
                                ),
                                remediation="Map time dimensions to DATE or TIMESTAMP columns.",
                            )
                        )

            if model.agg_time_dimension and model.agg_time_dimension not in time_dims:
                findings.append(
                    LintFinding(
                        category=LintCategory.SCHEMA_DRIFT,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-DRIFT-004",
                        location=model.name,
                        message=(
                            f"agg_time_dimension '{model.agg_time_dimension}' is not declared as "
                            f"a time dimension on model '{model.name}'."
                        ),
                        remediation="Declare a time dimension matching agg_time_dimension.",
                    )
                )

            for metric in model.metrics:
                if metric.type != "simple":
                    continue
                raw_expr = metric.expr or metric.name
                try:
                    expr_ast = validate_metric_expr_ast(raw_expr)
                except (sqlglot.errors.SqlglotError, ValueError) as exc:
                    findings.append(
                        LintFinding(
                            category=LintCategory.SCHEMA_DRIFT,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-DRIFT-005",
                            location=f"{model.name}.{metric.name}",
                            message=f"Unsafe or invalid SQL expression '{raw_expr}': {exc}",
                            remediation="Use a single safe PostgreSQL scalar expression.",
                        )
                    )
                    continue

                referenced_cols = [c.name for c in expr_ast.find_all(exp.Column)]
                for ref_col in referenced_cols:
                    if ref_col not in table_info.columns:
                        findings.append(
                            LintFinding(
                                category=LintCategory.SCHEMA_DRIFT,
                                severity=LintSeverity.ERROR,
                                rule_id="CF-DRIFT-006",
                                location=f"{model.name}.{metric.name}",
                                message=(
                                    f"Measure '{metric.name}' references missing column "
                                    f"'{model.name}.{ref_col}'."
                                ),
                                remediation="Reference only existing columns on the owning table.",
                            )
                        )

                if metric.agg in {"sum", "average"} and isinstance(expr_ast, exp.Column):
                    ref_info = table_info.columns.get(expr_ast.name)
                    if ref_info and ref_info.data_type not in _NUMERIC_TYPES:
                        findings.append(
                            LintFinding(
                                category=LintCategory.SCHEMA_DRIFT,
                                severity=LintSeverity.ERROR,
                                rule_id="CF-DRIFT-007",
                                location=f"{model.name}.{metric.name}",
                                message=(
                                    f"Numeric aggregation '{metric.agg}' applied directly to "
                                    f"non-numeric column '{model.name}.{ref_info.name}' "
                                    f"({ref_info.data_type})."
                                ),
                                remediation="Use a numeric column or CASE/CAST expression.",
                            )
                        )

    def _check_join_fanout_safety(
        self,
        registry: SemanticRegistry,
        warehouse: WarehouseCatalog,
        findings: list[LintFinding],
    ) -> list[tuple[str, str, str, str]]:
        """Category 2: Validate entity join graph, FK alignment, cycles, and chasm traps."""
        primary_entity_owner: dict[str, str] = {}
        unique_entity_owner: dict[str, str] = {}
        entity_edges: list[tuple[str, str, str, str]] = []

        for model in registry.models.values():
            primary_cols = [
                col for col in model.columns if col.entity and col.entity.type == "primary"
            ]
            if len(primary_cols) == 0 and not model.primary_entity:
                findings.append(
                    LintFinding(
                        category=LintCategory.JOIN_FANOUT_SAFETY,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-JOIN-001",
                        location=model.name,
                        message=f"Model '{model.name}' does not declare a primary entity.",
                        remediation="Annotate the PK column with `entity: {type: primary}`.",
                    )
                )
            elif len(primary_cols) > 1:
                findings.append(
                    LintFinding(
                        category=LintCategory.JOIN_FANOUT_SAFETY,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-JOIN-001",
                        location=model.name,
                        message=(
                            f"Semantic model '{model.name}' declares {len(primary_cols)} "
                            "primary entities; expected exactly 1."
                        ),
                        remediation="Keep a single primary entity per semantic model.",
                    )
                )
            for col in primary_cols:
                assert col.entity is not None
                primary_entity_owner[col.entity.name] = model.name

            for col in model.columns:
                if col.entity and col.entity.type in {"unique", "natural"}:
                    unique_entity_owner[col.entity.name] = model.name

        fk_lookup: dict[tuple[str, str], str] = {
            (fk.table_name, fk.column_name): fk.referenced_table for fk in warehouse.foreign_keys
        }
        has_fk_catalog = len(warehouse.foreign_keys) > 0
        join_graph: dict[str, set[str]] = defaultdict(set)

        for model in registry.models.values():
            for col in model.columns:
                if not col.entity or col.entity.type != "foreign":
                    continue
                target_model = primary_entity_owner.get(col.entity.name) or unique_entity_owner.get(
                    col.entity.name
                )
                if target_model is None:
                    findings.append(
                        LintFinding(
                            category=LintCategory.JOIN_FANOUT_SAFETY,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-JOIN-002",
                            location=f"{model.name}.{col.name}",
                            message=(
                                f"Foreign entity '{col.entity.name}' on '{model.name}.{col.name}' "
                                "has no matching primary or unique entity in the semantic registry."
                            ),
                            remediation="Declare the target primary entity on its dimension model.",
                        )
                    )
                    continue

                join_graph[model.name].add(target_model)
                entity_edges.append((model.name, col.name, target_model, col.entity.name))

                if has_fk_catalog:
                    fk_target = fk_lookup.get((model.name, col.name))
                    if fk_target is None:
                        findings.append(
                            LintFinding(
                                category=LintCategory.JOIN_FANOUT_SAFETY,
                                severity=LintSeverity.WARNING,
                                rule_id="CF-JOIN-003",
                                location=f"{model.name}.{col.name}",
                                message=(
                                    f"Foreign entity '{model.name}.{col.name}' -> '{target_model}' "
                                    "has no backing PostgreSQL foreign key constraint."
                                ),
                                remediation="Add a foreign key constraint or verify the join key.",
                            )
                        )
                    elif fk_target != target_model:
                        findings.append(
                            LintFinding(
                                category=LintCategory.JOIN_FANOUT_SAFETY,
                                severity=LintSeverity.ERROR,
                                rule_id="CF-JOIN-003",
                                location=f"{model.name}.{col.name}",
                                message=(
                                    f"Foreign entity '{model.name}.{col.name}' targets "
                                    f"'{target_model}', but PostgreSQL FK references '{fk_target}'."
                                ),
                                remediation="Match foreign entity target to the referenced table.",
                            )
                        )

        cycle = _has_cycle(join_graph)
        if cycle is not None:
            findings.append(
                LintFinding(
                    category=LintCategory.JOIN_FANOUT_SAFETY,
                    severity=LintSeverity.ERROR,
                    rule_id="CF-JOIN-004",
                    location=" -> ".join(cycle),
                    message=f"Cyclic entity join path detected: {' -> '.join(cycle)}.",
                    remediation="Break circular foreign edges to keep the star schema acyclic.",
                )
            )

        # Chasm-trap guard: block metrics combining measures across distinct fact tables
        fact_tables = {
            name
            for name, m in registry.models.items()
            if m.semantic_model.config.meta.table_role == "fact"
        }
        for metric in registry.metrics.values():
            if metric.type == "simple":
                continue
            source_models = _collect_metric_source_models(metric.name, registry)
            touched_facts = sorted(source_models & fact_tables)
            if len(touched_facts) > 1:
                findings.append(
                    LintFinding(
                        category=LintCategory.JOIN_FANOUT_SAFETY,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-JOIN-005",
                        location=metric.name,
                        message=(
                            f"Chasm-trap fan-out risk: composite metric '{metric.name}' combines "
                            f"measures from distinct fact tables ({', '.join(touched_facts)})."
                        ),
                        remediation=(
                            "Keep ratio/derived inputs on a single fact grain or pre-aggregate "
                            "each fact table at the shared dimension grain before joining."
                        ),
                    )
                )

        return entity_edges

    def _check_unused_and_undocumented(
        self,
        registry: SemanticRegistry,
        warehouse: WarehouseCatalog,
        pii_columns: set[tuple[str, str]],
        findings: list[LintFinding],
    ) -> None:
        """Category 3: Audit missing descriptions, orphan measures, uncovered columns, and PII."""
        referenced_metrics: set[str] = set()
        for metric in registry.metrics.values():
            referenced_metrics.update(_referenced_metric_names(metric))

        for model in registry.models.values():
            if not model.description.strip():
                findings.append(
                    LintFinding(
                        category=LintCategory.UNUSED_UNDOCUMENTED,
                        severity=LintSeverity.WARNING,
                        rule_id="CF-DOC-001",
                        location=model.name,
                        message=f"Semantic model '{model.name}' is missing a description.",
                        remediation="Add a clear business description for retrieval and docs.",
                    )
                )
            for col in model.columns:
                if not col.description.strip():
                    findings.append(
                        LintFinding(
                            category=LintCategory.UNUSED_UNDOCUMENTED,
                            severity=LintSeverity.WARNING,
                            rule_id="CF-DOC-002",
                            location=f"{model.name}.{col.name}",
                            message=f"Column '{model.name}.{col.name}' is missing a description.",
                            remediation="Document the business meaning of every exposed column.",
                        )
                    )
                if (model.name, col.name) in _KNOWN_PII_COLUMNS and not col.config.meta.pii:
                    findings.append(
                        LintFinding(
                            category=LintCategory.UNUSED_UNDOCUMENTED,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-DOC-006",
                            location=f"{model.name}.{col.name}",
                            message=(
                                f"Known PII column '{model.name}.{col.name}' is missing "
                                "`config.meta.pii: true` governance annotation."
                            ),
                            remediation="Mark PII columns with pii=true, allow_in_metrics=false.",
                        )
                    )

        for metric in registry.metrics.values():
            if not metric.description.strip():
                findings.append(
                    LintFinding(
                        category=LintCategory.UNUSED_UNDOCUMENTED,
                        severity=LintSeverity.WARNING,
                        rule_id="CF-DOC-003",
                        location=metric.name,
                        message=f"Metric '{metric.name}' is missing a description.",
                        remediation="Add an executive business description for the metric.",
                    )
                )
            if metric.is_governed_kpi:
                if not metric.label.strip():
                    findings.append(
                        LintFinding(
                            category=LintCategory.UNUSED_UNDOCUMENTED,
                            severity=LintSeverity.WARNING,
                            rule_id="CF-DOC-003",
                            location=metric.name,
                            message=f"Governed metric '{metric.name}' is missing a display label.",
                            remediation="Add a human-readable `label` field.",
                        )
                    )
                if not metric.config.meta.synonyms:
                    findings.append(
                        LintFinding(
                            category=LintCategory.UNUSED_UNDOCUMENTED,
                            severity=LintSeverity.WARNING,
                            rule_id="CF-DOC-003",
                            location=metric.name,
                            message=(
                                f"Governed metric '{metric.name}' has no search synonyms "
                                "(reduces Hybrid RRF recall on paraphrased executive questions)."
                            ),
                            remediation="Populate `config.meta.synonyms` with executive phrases.",
                        )
                    )
            elif metric.type == "simple" and metric.name not in referenced_metrics:
                findings.append(
                    LintFinding(
                        category=LintCategory.UNUSED_UNDOCUMENTED,
                        severity=LintSeverity.WARNING,
                        rule_id="CF-DOC-004",
                        location=metric.name,
                        message=(
                            f"Internal base measure '{metric.name}' is unused by any governed "
                            "ratio, derived, or cumulative metric."
                        ),
                        remediation="Remove unused internal measures or promote to a governed KPI.",
                    )
                )

            if metric.type == "simple" and metric.model_name:
                raw_expr = metric.expr or metric.name
                try:
                    expr_ast = sqlglot.parse_one(raw_expr, read="postgres")
                except sqlglot.errors.SqlglotError:
                    continue
                for col_node in expr_ast.find_all(exp.Column):
                    if (metric.model_name, col_node.name) in pii_columns:
                        findings.append(
                            LintFinding(
                                category=LintCategory.UNUSED_UNDOCUMENTED,
                                severity=LintSeverity.ERROR,
                                rule_id="CF-DOC-007",
                                location=f"{metric.model_name}.{metric.name}",
                                message=(
                                    f"Metric '{metric.name}' references PII-restricted column "
                                    f"'{metric.model_name}.{col_node.name}'."
                                ),
                                remediation="Never reference PII columns in analytical metrics.",
                            )
                        )

        # Warehouse table & column coverage audit
        for table_name, table_info in sorted(warehouse.tables.items()):
            model_opt: SemanticModelSpec | None = registry.models.get(table_name)
            if model_opt is None:
                findings.append(
                    LintFinding(
                        category=LintCategory.UNUSED_UNDOCUMENTED,
                        severity=LintSeverity.WARNING,
                        rule_id="CF-DOC-005",
                        location=table_name,
                        message=(
                            f"Warehouse table '{table_name}' is not covered by any semantic model."
                        ),
                        remediation=f"Author semantic/models/{table_name}.yml for this table.",
                    )
                )
                continue

            declared_cols = {c.name for c in model_opt.columns}
            for col_name in sorted(table_info.columns):
                if col_name not in declared_cols:
                    findings.append(
                        LintFinding(
                            category=LintCategory.UNUSED_UNDOCUMENTED,
                            severity=LintSeverity.WARNING,
                            rule_id="CF-DOC-005",
                            location=f"{table_name}.{col_name}",
                            message=(
                                f"Physical column '{table_name}.{col_name}' is undocumented "
                                f"in semantic model '{table_name}'."
                            ),
                            remediation="Declare and describe every exposed warehouse column.",
                        )
                    )

    def _check_formula_and_naming(
        self,
        registry: SemanticRegistry,
        findings: list[LintFinding],
    ) -> None:
        """Category 4: Enforce snake_case naming, acyclic metric refs, and NULLIF(..., 0) guards."""
        for model in registry.models.values():
            if not _SNAKE_CASE_RE.fullmatch(model.name):
                findings.append(
                    LintFinding(
                        category=LintCategory.FORMULA_NAMING,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-FORM-001",
                        location=model.name,
                        message=f"Model '{model.name}' violates lowercase snake_case convention.",
                        remediation="Rename model to match `^[a-z][a-z0-9_]*$`.",
                    )
                )
            for col in model.columns:
                if not _SNAKE_CASE_RE.fullmatch(col.name):
                    findings.append(
                        LintFinding(
                            category=LintCategory.FORMULA_NAMING,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-FORM-001",
                            location=f"{model.name}.{col.name}",
                            message=f"Column '{col.name}' violates snake_case convention.",
                            remediation="Use lowercase snake_case identifiers.",
                        )
                    )
                if col.entity and not _SNAKE_CASE_RE.fullmatch(col.entity.name):
                    findings.append(
                        LintFinding(
                            category=LintCategory.FORMULA_NAMING,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-FORM-001",
                            location=f"{model.name}.{col.name}",
                            message=(
                                f"Entity name '{col.entity.name}' violates lowercase snake_case."
                            ),
                            remediation="Rename entity to lowercase snake_case.",
                        )
                    )

        metric_graph: dict[str, set[str]] = defaultdict(set)
        for metric in registry.metrics.values():
            if not _SNAKE_CASE_RE.fullmatch(metric.name):
                findings.append(
                    LintFinding(
                        category=LintCategory.FORMULA_NAMING,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-FORM-001",
                        location=metric.name,
                        message=f"Metric '{metric.name}' violates lowercase snake_case convention.",
                        remediation="Rename metric to match `^[a-z][a-z0-9_]*$`.",
                    )
                )

            for dep in _referenced_metric_names(metric):
                metric_graph[metric.name].add(dep)
                if dep not in registry.metrics:
                    findings.append(
                        LintFinding(
                            category=LintCategory.FORMULA_NAMING,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-FORM-004",
                            location=metric.name,
                            message=(
                                f"Metric '{metric.name}' references undefined input metric '{dep}'."
                            ),
                            remediation="Define the referenced metric or fix the typo.",
                        )
                    )

            if find_unsupported_metric_filter(metric) is not None:
                findings.append(
                    LintFinding(
                        category=LintCategory.FORMULA_NAMING,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-FORM-008",
                        location=metric.name,
                        message=(
                            f"Metric '{metric.name}' declares a filter clause, which is not yet "
                            "supported by the AST metric compiler (fail-closed)."
                        ),
                        remediation="Express row conditions inside a governed CASE measure expr.",
                    )
                )

            if metric.type == "simple":
                raw_simple_expr = metric.expr or metric.name
                try:
                    validate_metric_expr_ast(raw_simple_expr)
                except (sqlglot.errors.SqlglotError, ValueError) as exc:
                    findings.append(
                        LintFinding(
                            category=LintCategory.FORMULA_NAMING,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-FORM-007",
                            location=metric.name,
                            message=(
                                f"Security violation in measure '{metric.name}' expression: {exc}"
                            ),
                            remediation="Remove multi-statements, subqueries, or banned functions.",
                        )
                    )

            if metric.type == "derived" and metric.expr:
                try:
                    expr_ast = validate_metric_expr_ast(metric.expr)
                except (sqlglot.errors.SqlglotError, ValueError) as exc:
                    findings.append(
                        LintFinding(
                            category=LintCategory.FORMULA_NAMING,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-FORM-007",
                            location=metric.name,
                            message=f"Unsafe or invalid derived expr in '{metric.name}': {exc}",
                            remediation="Use a single safe arithmetic expr over input aliases.",
                        )
                    )
                    continue

                allowed_aliases = {inp.alias or inp.name for inp in metric.input_metrics}
                for col_node in expr_ast.find_all(exp.Column):
                    if col_node.table or col_node.name not in allowed_aliases:
                        ref_label = (
                            f"{col_node.table}.{col_node.name}" if col_node.table else col_node.name
                        )
                        findings.append(
                            LintFinding(
                                category=LintCategory.FORMULA_NAMING,
                                severity=LintSeverity.ERROR,
                                rule_id="CF-FORM-007",
                                location=metric.name,
                                message=(
                                    f"Derived metric '{metric.name}' references undeclared or "
                                    f"external identifier '{ref_label}'."
                                ),
                                remediation="Reference only declared input_metrics aliases.",
                            )
                        )

                for div_node in expr_ast.find_all(exp.Div):
                    if not _is_nullif_zero_guarded(div_node.expression):
                        findings.append(
                            LintFinding(
                                category=LintCategory.FORMULA_NAMING,
                                severity=LintSeverity.ERROR,
                                rule_id="CF-FORM-006",
                                location=metric.name,
                                message=(
                                    f"Unguarded division in derived metric '{metric.name}': "
                                    f"divisor '{div_node.expression.sql(dialect='postgres')}' "
                                    "must be wrapped in NULLIF(..., 0)."
                                ),
                                remediation="Wrap every denominator in `NULLIF(<denom>, 0)`.",
                            )
                        )

        metric_cycle = _has_cycle(metric_graph)
        if metric_cycle is not None:
            findings.append(
                LintFinding(
                    category=LintCategory.FORMULA_NAMING,
                    severity=LintSeverity.ERROR,
                    rule_id="CF-FORM-005",
                    location=" -> ".join(metric_cycle),
                    message=f"Cyclic metric dependency detected: {' -> '.join(metric_cycle)}.",
                    remediation="Remove circular metric references.",
                )
            )

    def _build_lineage_and_check(
        self,
        registry: SemanticRegistry,
        warehouse: WarehouseCatalog,
        pii_columns: set[tuple[str, str]],
        findings: list[LintFinding],
    ) -> LineageDAG:
        """Category 5: Compile governed metrics, run sqlglot qualify + lineage, and build DAG."""
        raw_schema: dict[str, object] = dict(warehouse.to_sqlglot_schema())
        sqlglot_schema = ensure_schema(raw_schema, dialect="postgres")
        nodes_by_id: dict[str, LineageNode] = {}
        edges_seen: set[tuple[str, str, str]] = set()
        edges: list[LineageEdge] = []
        metric_lineages: dict[str, MetricLineage] = {}
        column_to_metrics: dict[str, set[str]] = defaultdict(set)

        def _add_node(node: LineageNode) -> None:
            nodes_by_id.setdefault(node.node_id, node)

        def _add_edge(src: str, dst: str, relation: str = "feeds") -> None:
            key = (src, dst, relation)
            if key not in edges_seen and src != dst:
                edges_seen.add(key)
                edges.append(LineageEdge(source=src, target=dst, relation=relation))

        for metric_name, metric in registry.governed_metrics.items():
            try:
                compiled_sql = compile_metric_sql(metric_name, registry)
                parsed_ast = sqlglot.parse_one(compiled_sql, read="postgres")
                qualified_ast = qualify(
                    parsed_ast,
                    schema=sqlglot_schema,
                    dialect="postgres",
                    quote_identifiers=False,
                    validate_qualify_columns=True,
                )
                for div_node in qualified_ast.find_all(exp.Div):
                    if not _is_nullif_zero_guarded(div_node.expression):
                        findings.append(
                            LintFinding(
                                category=LintCategory.FORMULA_NAMING,
                                severity=LintSeverity.ERROR,
                                rule_id="CF-FORM-006",
                                location=metric_name,
                                message=(
                                    f"Compiled SQL for '{metric_name}' contains an unguarded "
                                    "division without NULLIF(..., 0)."
                                ),
                                remediation="Wrap every denominator in NULLIF(..., 0).",
                            )
                        )
                root_lineage = lineage.lineage(
                    metric_name,
                    qualified_ast,
                    schema=sqlglot_schema,
                    dialect="postgres",
                )
            except Exception as exc:  # noqa: BLE001 - capture any compilation/lineage error
                findings.append(
                    LintFinding(
                        category=LintCategory.LINEAGE_COMPLETENESS,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-LIN-001",
                        location=metric_name,
                        message=f"Failed to compile or trace lineage for '{metric_name}': {exc}",
                        remediation="Fix metric expression, models, or schema definitions.",
                    )
                )
                continue

            metric_node_id = f"metric:{metric_name}"
            _add_node(
                LineageNode(
                    node_id=metric_node_id,
                    node_type="metric",
                    label=metric.label or metric_name,
                    expression_sql=compiled_sql,
                )
            )

            upstream_cols: set[str] = set()
            upstream_tables: set[str] = set()
            metric_node_ids: set[str] = {metric_node_id}

            def _record_physical_column(
                table_node: exp.Table,
                raw_col_name: str,
                target_id: str,
                *,
                relation: str,
                _m_name: str = metric_name,
                _up_cols: set[str] = upstream_cols,
                _up_tables: set[str] = upstream_tables,
                _m_nids: set[str] = metric_node_ids,
            ) -> str:
                table_name = table_node.name.strip('"')
                col_name = raw_col_name.split(".")[-1].strip('"')
                col_fqn = f"{table_name}.{col_name}"
                col_id = f"col:{col_fqn}"
                _add_node(
                    LineageNode(
                        node_id=col_id,
                        node_type="physical_column",
                        label=col_fqn,
                        table_name=table_name,
                        column_name=col_name,
                    )
                )
                _add_edge(col_id, target_id, relation=relation)
                _up_cols.add(col_fqn)
                _up_tables.add(table_name)
                _m_nids.add(col_id)
                column_to_metrics[col_fqn].add(_m_name)
                return col_fqn

            def _walk_lineage(
                lin_node: lineage.Node,
                target_id: str,
                *,
                _m_name: str = metric_name,
                _m_node_id: str = metric_node_id,
                _m_nids: set[str] = metric_node_ids,
            ) -> None:
                if isinstance(lin_node.expression, exp.Table):
                    _record_physical_column(
                        lin_node.expression,
                        lin_node.name,
                        target_id,
                        relation="source_column",
                    )
                    return

                clean_node_name = lin_node.name.replace('"', "")
                if target_id == _m_node_id and clean_node_name == _m_name:
                    next_target = _m_node_id
                else:
                    inter_id = f"inter:{_m_name}:{clean_node_name}"
                    _add_node(
                        LineageNode(
                            node_id=inter_id,
                            node_type="intermediate",
                            label=clean_node_name,
                            expression_sql=lin_node.expression.sql(dialect="postgres"),
                        )
                    )
                    _add_edge(inter_id, target_id, relation="derives")
                    _m_nids.add(inter_id)
                    next_target = inter_id

                for child in lin_node.downstream:
                    _walk_lineage(child, next_target)

            _walk_lineage(root_lineage, metric_node_id)

            # Trace agg_time_dimension provenance when compiled SQL selects `metric_period`
            time_dim_col: str | None = None
            select_aliases = (
                {s.alias_or_name for s in qualified_ast.selects}
                if isinstance(qualified_ast, exp.Select)
                else set()
            )
            if "metric_period" in select_aliases:
                try:
                    period_lineage = lineage.lineage(
                        "metric_period",
                        qualified_ast,
                        schema=sqlglot_schema,
                        dialect="postgres",
                    )
                    for pnode in period_lineage.walk():
                        if isinstance(pnode.expression, exp.Table):
                            time_dim_col = _record_physical_column(
                                pnode.expression,
                                pnode.name,
                                metric_node_id,
                                relation="time_grain",
                            )
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "Optional metric_period lineage skipped for '%s': %s",
                        metric_name,
                        exc,
                    )

            if not upstream_cols:
                findings.append(
                    LintFinding(
                        category=LintCategory.LINEAGE_COMPLETENESS,
                        severity=LintSeverity.ERROR,
                        rule_id="CF-LIN-002",
                        location=metric_name,
                        message=(
                            f"Governed metric '{metric_name}' resolved to 0 physical warehouse "
                            "columns in sqlglot.lineage."
                        ),
                        remediation="Ensure metric traces to physical warehouse columns.",
                    )
                )

            for col_fqn in sorted(upstream_cols):
                parts = col_fqn.split(".", maxsplit=1)
                if len(parts) == 2 and (parts[0], parts[1]) in pii_columns:
                    findings.append(
                        LintFinding(
                            category=LintCategory.LINEAGE_COMPLETENESS,
                            severity=LintSeverity.ERROR,
                            rule_id="CF-LIN-003",
                            location=metric_name,
                            message=(
                                f"PII lineage violation: governed metric '{metric_name}' traces "
                                f"to PII-restricted column '{col_fqn}'."
                            ),
                            remediation="Remove PII column dependency from governed metric math.",
                        )
                    )

            metric_lineages[metric_name] = MetricLineage(
                metric_name=metric_name,
                metric_label=metric.label or metric_name,
                metric_type=metric.type,
                compiled_sql=compiled_sql,
                upstream_columns=sorted(upstream_cols),
                upstream_tables=sorted(upstream_tables),
                time_dimension_column=time_dim_col,
                node_ids=sorted(metric_node_ids),
            )

        return LineageDAG(
            nodes=sorted(nodes_by_id.values(), key=lambda n: (n.node_type, n.node_id)),
            edges=sorted(edges, key=lambda e: (e.source, e.target, e.relation)),
            metrics=metric_lineages,
            column_to_metrics={k: sorted(v) for k, v in sorted(column_to_metrics.items())},
        )


def export_governance_json(report: GovernanceReport) -> str:
    """Serialize a CertyFAST GovernanceReport to canonical indented JSON."""
    return json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=False) + "\n"


def _mermaid_safe_id(raw: str) -> str:
    """Sanitize an arbitrary node identifier into a valid Mermaid node ID."""
    return re.sub(r"[^A-Za-z0-9_]", "_", raw)


def export_governance_markdown(report: GovernanceReport) -> str:
    """Render a CertyFAST GovernanceReport as Markdown documentation with Mermaid diagrams."""
    status_label = "PASS" if report.passed else "FAIL"
    score_line = (
        f"- **Governance Health Score**: **{report.health_score} / {report.max_score}** "
        f"({status_label})"
    )
    counts_line = (
        f"- **Errors**: {report.error_count} | **Warnings**: {report.warning_count} | "
        f"**Info**: {report.info_count}"
    )
    lines: list[str] = [
        "# SentinelBI Semantic Governance Report (CertyFAST)",
        "",
        score_line,
        counts_line,
        (
            f"- **Coverage**: {report.model_count} semantic models, "
            f"{report.measure_count} simple measures, {report.governed_metric_count} governed KPIs"
        ),
        "",
        "## 1. CertyFAST Five-Category Scorecard",
        "",
        "| Category | Score | Errors | Warnings | Info |",
        "| :--- | :---: | :---: | :---: | :---: |",
    ]
    for cat in report.categories:
        lines.append(
            f"| `{cat.category.value}` | {cat.score} / {cat.max_score} | "
            f"{cat.error_count} | {cat.warning_count} | {cat.info_count} |"
        )

    lines.extend(["", "## 2. Entity Relationship & Join Graph", ""])
    if report.entity_edges:
        lines.append("```mermaid")
        lines.append("erDiagram")
        for from_model, from_col, to_model, entity_name in sorted(report.entity_edges):
            lines.append(f'    {to_model} ||--o{{ {from_model} : "{entity_name} ({from_col})"')
        lines.append("```")
    else:
        lines.append("_No foreign entity relationships declared._")

    lines.extend(
        [
            "",
            "## 3. Governed Metrics Catalog",
            "",
            "| Metric | Label | Type | Upstream Physical Columns | Compiled PostgreSQL SQL |",
            "| :--- | :--- | :---: | :--- | :--- |",
        ]
    )
    for m_name, m_lin in report.lineage_dag.metrics.items():
        cols_md = ", ".join(f"`{c}`" for c in m_lin.upstream_columns) or "_none_"
        sql_oneline = " ".join(m_lin.compiled_sql.split()).replace("|", "\\|")
        lines.append(
            f"| `{m_name}` | {m_lin.metric_label} | `{m_lin.metric_type}` | "
            f"{cols_md} | `{sql_oneline}` |"
        )

    lines.extend(["", "## 4. Column-to-Metric Lineage DAG (`sqlglot.lineage`)", ""])
    if report.lineage_dag.nodes:
        lines.append("```mermaid")
        lines.append("flowchart LR")
        for node in report.lineage_dag.nodes:
            mid = _mermaid_safe_id(node.node_id)
            safe_label = node.label.replace('"', "'")
            if node.node_type == "physical_column":
                lines.append(f'    {mid}[("{safe_label}")]')
            elif node.node_type == "metric":
                lines.append(f'    {mid}["{safe_label}"]')
            else:
                lines.append(f'    {mid}("{safe_label}")')
        for edge in report.lineage_dag.edges:
            src_id = _mermaid_safe_id(edge.source)
            dst_id = _mermaid_safe_id(edge.target)
            lines.append(f"    {src_id} -->|{edge.relation}| {dst_id}")
        lines.append("```")
    else:
        lines.append("_No lineage nodes generated._")

    lines.extend(["", "## 5. Governance Audit Findings", ""])
    if report.findings:
        lines.extend(
            [
                "| Severity | Category | Rule | Location | Message |",
                "| :---: | :--- | :--- | :--- | :--- |",
            ]
        )
        for f in report.findings:
            safe_msg = f.message.replace("|", "\\|")
            lines.append(
                f"| `{f.severity.value}` | `{f.category.value}` | `{f.rule_id}` | "
                f"`{f.location}` | {safe_msg} |"
            )
    else:
        lines.append("All five CertyFAST governance gates passed with zero findings.")

    return "\n".join(lines) + "\n"


def write_governance_docs(report: GovernanceReport, output_dir: Path) -> tuple[Path, Path]:
    """Write both JSON and Markdown CertyFAST governance artifacts to `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "semantic_governance_report.json"
    md_path = output_dir / "semantic_governance_report.md"
    json_path.write_text(export_governance_json(report), encoding="utf-8")
    md_path.write_text(export_governance_markdown(report), encoding="utf-8")
    return json_path, md_path


async def _run_cli(semantic_dir: Path, live_db: bool, out_dir: Path | None) -> int:
    registry, loader_findings = load_semantic_registry(semantic_dir)
    if live_db:
        settings = get_settings()
        engine = create_reader_engine(settings)
        try:
            warehouse = await introspect_postgres_catalog(engine)
        finally:
            await engine.dispose()
    else:
        warehouse = build_catalog_from_sqlalchemy()

    report = CertyFastLinter().lint(registry, warehouse, loader_findings=loader_findings)
    print(
        f"CertyFAST Health Score: {report.health_score}/{report.max_score} "
        f"(passed={report.passed}, errors={report.error_count}, warnings={report.warning_count}, "
        f"models={report.model_count}, governed_metrics={report.governed_metric_count})"
    )
    for finding in report.findings:
        print(
            f"  [{finding.severity.value}] {finding.rule_id} ({finding.category.value}) "
            f"{finding.location}: {finding.message}"
        )
    if out_dir is not None:
        json_path, md_path = write_governance_docs(report, out_dir)
        print(f"Exported governance docs: {json_path} & {md_path}")
    return 0 if report.passed else 1


def main() -> None:
    """CLI entrypoint for running CertyFAST semantic governance validation."""
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Run SentinelBI CertyFAST semantic governance linter."
    )
    parser.add_argument(
        "--semantic-dir",
        type=Path,
        default=settings.semantic_dir,
        help="Path to semantic YAML directory",
    )
    parser.add_argument(
        "--live-db",
        action="store_true",
        help="Introspect live PostgreSQL catalog via sentinel_reader instead of ORM metadata",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Optional directory to write JSON and Markdown governance reports",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run_cli(args.semantic_dir, args.live_db, args.out_dir)))


if __name__ == "__main__":
    main()
