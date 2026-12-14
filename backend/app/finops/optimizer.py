"""FinOps SQLGlot AST Query Optimizer and PostgreSQL EXPLAIN (FORMAT JSON) Cost Analyzer.

Purpose:
    Rewrites non-SARGable temporal predicates into partition-pruning half-open ranges,
    prunes unreferenced CTE/subquery projections, inspects PostgreSQL 18 `EXPLAIN (FORMAT JSON)`
    plans before/after rewriting, and attributes simulated FinOps CU-second and USD/1k-run costs.

Responsibilities:
    - Converts `EXTRACT(YEAR|MONTH|QUARTER FROM col)` and `DATE_TRUNC(...)` filters into
      half-open `[start, end)` `DATE` range predicates so PostgreSQL prunes partitions.
    - Prunes unused projections inside CTEs and derived subqueries using `sqlglot.optimizer.scope`.
    - Recursively analyzes PostgreSQL `EXPLAIN (FORMAT JSON)` trees capturing `Total Cost`,
      `Seq Scan` counts/relations, leaf bytes scanned, explicit `Subplans Removed`, and
      planning-time partition scan reduction across `fact_sales_YYYY_MM`.
    - Models cloud warehouse FinOps savings (`CU_sec = 0.00045 * TotalCost + 0.012 * ScannedMB`,
      `$0.0005 / CU-second` -> `USD / 1,000 runs`).

Dependencies:
    - `sqlglot[c]`, `pydantic`, `sqlalchemy`, `app.db.session.run_in_rls_transaction`,
      and `app.governance.personas.UserContext`.

Integration:
    Invoked by LangGraph node 4 (`firewall_and_finops`) immediately after `SqlFirewall` approval.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Any

import sqlglot
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import build_scope

from app.db.session import run_in_rls_transaction
from app.governance.personas import UserContext

_PARTITION_TABLE_RE = re.compile(r"^fact_sales_20\d{2}_\d{2}$", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")
_INDEX_SCAN_TYPES: frozenset[str] = frozenset(
    {"Index Scan", "Index Only Scan", "Bitmap Heap Scan", "Bitmap Index Scan"}
)
_SCAN_NODE_SUFFIXES: tuple[str, ...] = ("Scan",)

_CU_COST_COEFF = 0.00045
_CU_MB_COEFF = 0.012
_USD_PER_CU_SECOND = 0.0005
_RUNS_PER_COST_UNIT = 1000.0


class PlanMetrics(BaseModel):
    """Structured telemetry extracted from a PostgreSQL `EXPLAIN (FORMAT JSON)` plan tree."""

    model_config = ConfigDict(extra="forbid")

    total_cost: float
    startup_cost: float
    seq_scan_count: int = 0
    index_scan_count: int = 0
    seq_scan_relations: list[str] = Field(default_factory=list)
    leaf_bytes: int = 0
    scanned_mb: float = 0.0
    explicit_subplans_removed: int = 0
    partitions_scanned: int = 0
    estimated_cu_seconds: float = 0.0
    estimated_usd_per_1k_runs: float = 0.0


class FinOpsOptimizationResult(BaseModel):
    """Before/after SQL rewrite diff, EXPLAIN metrics, and simulated FinOps cost savings."""

    model_config = ConfigDict(extra="forbid")

    original_sql: str
    optimized_sql: str
    rewrites_applied: list[str] = Field(default_factory=list)
    before_plan: PlanMetrics | None = None
    after_plan: PlanMetrics | None = None
    subplans_removed: int = 0
    estimated_cu_saved_pct: float = 0.0
    estimated_bytes_saved_pct: float = 0.0
    estimated_usd_saved_per_1k_runs: float = 0.0


def compute_simulated_finops_cost(total_cost: float, scanned_mb: float) -> tuple[float, float]:
    """Compute modeled `(cu_seconds, usd_per_1k_runs)` from planner cost and scanned MB."""
    cu_seconds = round(
        _CU_COST_COEFF * max(0.0, total_cost) + _CU_MB_COEFF * max(0.0, scanned_mb), 6
    )
    usd_per_1k = round(cu_seconds * _USD_PER_CU_SECOND * _RUNS_PER_COST_UNIT, 4)
    return cu_seconds, usd_per_1k


def _split_conjuncts(expr: exp.Expr) -> list[exp.Expr]:
    """Flatten top-level `AND` chains (unwrapping outer parentheses) into a list of conjuncts."""
    current = expr
    while isinstance(current, exp.Paren) and current.this is not None:
        current = current.this
    if isinstance(current, exp.And):
        return _split_conjuncts(current.this) + _split_conjuncts(current.expression)
    return [current]


def _join_conjuncts(conjuncts: list[exp.Expr]) -> exp.Expr:
    """Combine non-empty conjuncts back into a left-associative `AND` AST."""
    result = conjuncts[0]
    for item in conjuncts[1:]:
        result = exp.and_(result, item)
    return result


def _parse_int_literal(node: exp.Expr) -> int | None:
    """Extract an integer literal (including cast/quoted numeric literals)."""
    target = node
    if isinstance(target, exp.Cast) and target.this is not None:
        target = target.this
    if isinstance(target, exp.Literal):
        try:
            return int(str(target.this))
        except ValueError:
            return None
    return None


def _parse_date_literal(node: exp.Expr) -> date | None:
    """Extract a `YYYY-MM-DD` date from a DATE cast or string literal."""
    target = node
    if isinstance(target, exp.Cast) and target.this is not None:
        target = target.this
    if isinstance(target, exp.Literal) and target.is_string:
        match = _ISO_DATE_RE.match(str(target.this).strip())
        if match:
            try:
                return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                return None
    return None


def _build_date_literal_ast(d: date) -> exp.Expr:
    """Build `CAST('YYYY-MM-DD' AS DATE)` which SQLGlot emits cleanly in Postgres dialect."""
    return exp.cast(
        exp.Literal.string(d.isoformat()),
        exp.DataType.build("DATE", dialect="postgres"),
    )


def _build_half_open_range(col: exp.Column, start: date, end: date) -> exp.Expr:
    """Build `col >= DATE '<start>' AND col < DATE '<end>'`."""
    return exp.and_(
        exp.GTE(this=col.copy(), expression=_build_date_literal_ast(start)),
        exp.LT(this=col.copy(), expression=_build_date_literal_ast(end)),
    )


def _column_key(col: exp.Column) -> tuple[str, str]:
    return ((col.table or "").lower(), col.name.lower())


def _extract_part_eq(node: exp.Expr) -> tuple[str, exp.Column, int] | None:
    """Match `EXTRACT(YEAR|MONTH|QUARTER FROM col) = <int>` on either side of `=`."""
    if not isinstance(node, exp.EQ):
        return None
    for lhs, rhs in ((node.this, node.expression), (node.expression, node.this)):
        if isinstance(lhs, exp.Extract) and isinstance(lhs.expression, exp.Column):
            unit = (lhs.this.name if lhs.this is not None else "").upper()
            val = _parse_int_literal(rhs)
            if unit in {"YEAR", "MONTH", "QUARTER"} and val is not None:
                return unit, lhs.expression, val
    return None


def _extract_date_trunc_eq(node: exp.Expr) -> tuple[str, exp.Column, date] | None:
    """Match `DATE_TRUNC(unit, col) = <date>` across SQLGlot 30.x AST node types."""
    if not isinstance(node, exp.EQ):
        return None
    for lhs, rhs in ((node.this, node.expression), (node.expression, node.this)):
        dt_val = _parse_date_literal(rhs)
        if dt_val is None:
            continue
        if isinstance(lhs, (exp.TimestampTrunc, exp.DateTrunc)) and isinstance(
            lhs.this, exp.Column
        ):
            unit_node = lhs.args.get("unit")
            unit = (unit_node.name if unit_node is not None else "").lower()
            if unit in {"day", "month", "quarter", "year"}:
                return unit, lhs.this, dt_val
        if isinstance(lhs, exp.Anonymous) and lhs.name.lower() == "date_trunc":
            args = lhs.expressions
            if (
                len(args) == 2
                and isinstance(args[0], exp.Literal)
                and args[0].is_string
                and isinstance(args[1], exp.Column)
            ):
                unit = str(args[0].this).lower()
                if unit in {"day", "month", "quarter", "year"}:
                    return unit, args[1], dt_val
    return None


def _bucket_bounds(unit: str, anchor: date) -> tuple[date, date]:
    """Compute exact half-open `[start, end)` bucket dates for a DATE_TRUNC unit."""
    if unit == "day":
        return anchor, anchor + timedelta(days=1)
    if unit == "month":
        start = date(anchor.year, anchor.month, 1)
        end = (
            date(anchor.year + 1, 1, 1)
            if anchor.month == 12
            else date(anchor.year, anchor.month + 1, 1)
        )
        return start, end
    if unit == "quarter":
        q_start_month = ((anchor.month - 1) // 3) * 3 + 1
        start = date(anchor.year, q_start_month, 1)
        end = (
            date(anchor.year + 1, 1, 1)
            if q_start_month == 10
            else date(anchor.year, q_start_month + 3, 1)
        )
        return start, end
    # unit == "year"
    return date(anchor.year, 1, 1), date(anchor.year + 1, 1, 1)


def _rewrite_where_sargable(where_node: exp.Where, rewrites: list[str]) -> None:
    """Rewrite non-SARGable EXTRACT / DATE_TRUNC conjuncts in a WHERE clause in place."""
    if where_node.this is None:
        return
    conjuncts = _split_conjuncts(where_node.this)

    # First pass: index EXTRACT(YEAR|MONTH|QUARTER FROM col) = int by column key
    # Keep lists per unit so duplicate predicates on the same unit are never dropped silently.
    extract_by_col: dict[tuple[str, str], dict[str, list[tuple[int, exp.Column, int]]]] = {}
    for idx, conj in enumerate(conjuncts):
        matched = _extract_part_eq(conj)
        if matched is None:
            continue
        unit, col, val = matched
        key = _column_key(col)
        extract_by_col.setdefault(key, {}).setdefault(unit, []).append((idx, col, val))

    consumed: set[int] = set()
    additions: list[exp.Expr] = []

    for parts in extract_by_col.values():
        years = parts.get("YEAR", [])
        months = parts.get("MONTH", [])
        quarters = parts.get("QUARTER", [])
        if len(years) == 1 and len(months) == 1:
            y_idx, col, year = years[0]
            m_idx, _, month = months[0]
            if 1900 <= year <= 2200 and 1 <= month <= 12:
                start = date(year, month, 1)
                end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
                consumed.update({y_idx, m_idx})
                additions.append(_build_half_open_range(col, start, end))
                rewrites.append("sargable_extract_year_month")
                continue
        if len(years) == 1 and len(quarters) == 1:
            y_idx, col, year = years[0]
            q_idx, _, quarter = quarters[0]
            if 1900 <= year <= 2200 and 1 <= quarter <= 4:
                q_start_month = (quarter - 1) * 3 + 1
                start = date(year, q_start_month, 1)
                end = (
                    date(year + 1, 1, 1)
                    if q_start_month == 10
                    else date(year, q_start_month + 3, 1)
                )
                consumed.update({y_idx, q_idx})
                additions.append(_build_half_open_range(col, start, end))
                rewrites.append("sargable_extract_year_quarter")
                continue
        if len(years) == 1 and not months and not quarters:
            y_idx, col, year = years[0]
            if 1900 <= year <= 2200:
                consumed.add(y_idx)
                additions.append(
                    _build_half_open_range(col, date(year, 1, 1), date(year + 1, 1, 1))
                )
                rewrites.append("sargable_extract_year")

    # Second pass: rewrite remaining DATE_TRUNC equality predicates
    new_conjuncts: list[exp.Expr] = []
    for idx, conj in enumerate(conjuncts):
        if idx in consumed:
            continue
        dt_match = _extract_date_trunc_eq(conj)
        if dt_match is not None:
            unit, col, anchor = dt_match
            start, end = _bucket_bounds(unit, anchor)
            new_conjuncts.append(_build_half_open_range(col, start, end))
            rewrites.append(f"sargable_date_trunc_{unit}")
        else:
            new_conjuncts.append(conj)

    new_conjuncts.extend(additions)
    if new_conjuncts:
        where_node.set("this", _join_conjuncts(new_conjuncts))


def _prune_unused_cte_projections(ast: exp.Expr, rewrites: list[str]) -> None:
    """Prune unreferenced SELECT projections inside CTEs and derived subqueries."""
    root_scope = build_scope(ast)
    if root_scope is None:
        return

    # Track for each child Scope whether any parent uses `*` on it and which column names are used.
    referenced_cols: dict[int, set[str]] = {}
    has_star_consumer: set[int] = set()

    for scope in root_scope.traverse():
        scope_aliases: dict[str, int] = {}
        for alias, (_, source) in scope.selected_sources.items():
            if not isinstance(source, exp.Table):
                scope_aliases[alias.lower()] = id(source)

        if not scope_aliases:
            continue

        # Detect star selection on derived scopes
        select_expr = scope.expression
        if isinstance(select_expr, exp.Select):
            for proj in select_expr.expressions:
                if isinstance(proj, exp.Star):
                    has_star_consumer.update(scope_aliases.values())
                elif isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star):
                    tbl = (proj.table or "").lower()
                    if tbl in scope_aliases:
                        has_star_consumer.add(scope_aliases[tbl])

        for col in scope.columns:
            tbl = (col.table or "").lower()
            col_name = col.name.lower()
            if tbl in scope_aliases:
                referenced_cols.setdefault(scope_aliases[tbl], set()).add(col_name)
            elif not tbl and len(scope_aliases) == 1:
                only_id = next(iter(scope_aliases.values()))
                referenced_cols.setdefault(only_id, set()).add(col_name)

    for scope in root_scope.traverse():
        if scope is root_scope or id(scope) in has_star_consumer:
            continue
        used = referenced_cols.get(id(scope))
        if not used:
            continue
        select_node = scope.expression
        if not isinstance(select_node, exp.Select):
            continue
        if select_node.args.get("distinct") or isinstance(select_node.parent, exp.Union):
            continue

        kept: list[exp.Expr] = []
        pruned_any = False
        for proj in select_node.expressions:
            if isinstance(proj, exp.Star) or (
                isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star)
            ):
                # Cannot prune unexpanded star safely here
                return
            out_name = proj.alias_or_name.lower()
            if out_name in used:
                kept.append(proj)
            else:
                pruned_any = True

        if pruned_any and kept:
            select_node.set("expressions", kept)
            rewrites.append("projection_pruning")


def analyze_explain_plan(plan_json: Any) -> PlanMetrics:
    """Recursively inspect PostgreSQL `EXPLAIN (FORMAT JSON)` output into FinOps metrics."""
    parsed = json.loads(plan_json) if isinstance(plan_json, str) else plan_json
    if isinstance(parsed, list) and parsed:
        root_plan = parsed[0].get("Plan", {})
    elif isinstance(parsed, dict):
        root_plan = parsed.get("Plan", parsed)
    else:
        raise ValueError("Unexpected PostgreSQL EXPLAIN (FORMAT JSON) payload shape")

    total_cost = float(root_plan.get("Total Cost", 0.0) or 0.0)
    startup_cost = float(root_plan.get("Startup Cost", 0.0) or 0.0)

    seq_scan_count = 0
    index_scan_count = 0
    seq_scan_relations: list[str] = []
    leaf_bytes = 0
    explicit_subplans_removed = 0
    partitions_scanned = 0

    def _walk(node: dict[str, Any]) -> None:
        nonlocal seq_scan_count, index_scan_count, leaf_bytes
        nonlocal explicit_subplans_removed, partitions_scanned

        node_type = str(node.get("Node Type", ""))
        rel_name = node.get("Relation Name")
        children = node.get("Plans") or []

        if node_type == "Seq Scan":
            seq_scan_count += 1
            if isinstance(rel_name, str):
                seq_scan_relations.append(rel_name)
        elif node_type in _INDEX_SCAN_TYPES:
            index_scan_count += 1

        if node_type in {"Append", "Merge Append"}:
            explicit_subplans_removed += int(node.get("Subplans Removed", 0) or 0)

        if isinstance(rel_name, str) and _PARTITION_TABLE_RE.match(rel_name):
            partitions_scanned += 1

        is_leaf = not children or node_type.endswith(_SCAN_NODE_SUFFIXES)
        if is_leaf and node_type != "Result":
            plan_rows = max(0, int(node.get("Plan Rows", 0) or 0))
            plan_width = max(0, int(node.get("Plan Width", 0) or 0))
            leaf_bytes += plan_rows * plan_width

        for child in children:
            if isinstance(child, dict):
                _walk(child)

    _walk(root_plan)
    scanned_mb = round(leaf_bytes / (1024.0 * 1024.0), 6)
    cu_seconds, usd_per_1k = compute_simulated_finops_cost(total_cost, scanned_mb)

    return PlanMetrics(
        total_cost=round(total_cost, 4),
        startup_cost=round(startup_cost, 4),
        seq_scan_count=seq_scan_count,
        index_scan_count=index_scan_count,
        seq_scan_relations=seq_scan_relations,
        leaf_bytes=leaf_bytes,
        scanned_mb=scanned_mb,
        explicit_subplans_removed=explicit_subplans_removed,
        partitions_scanned=partitions_scanned,
        estimated_cu_seconds=cu_seconds,
        estimated_usd_per_1k_runs=usd_per_1k,
    )


class FinOpsOptimizer:
    """SQLGlot AST SARGable/projection rewriter paired with live EXPLAIN (FORMAT JSON) analysis."""

    def rewrite_sql(self, sql: str) -> tuple[str, list[str]]:
        """Apply deterministic SARGable temporal rewrites and CTE projection pruning."""
        try:
            ast = sqlglot.parse_one(sql, read="postgres")
        except SqlglotError:
            return sql, []

        rewrites: list[str] = []
        for select_node in ast.find_all(exp.Select):
            where_node = select_node.args.get("where")
            if isinstance(where_node, exp.Where):
                _rewrite_where_sargable(where_node, rewrites)

        _prune_unused_cte_projections(ast, rewrites)

        unique_rewrites = list(dict.fromkeys(rewrites))
        optimized_sql = ast.sql(dialect="postgres") if unique_rewrites else sql
        return optimized_sql, unique_rewrites

    async def explain_sql(
        self,
        sql: str,
        reader_engine: AsyncEngine,
        user: UserContext,
    ) -> PlanMetrics:
        """Execute read-only `EXPLAIN (FORMAT JSON)` inside a verified RLS transaction."""
        stmts = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
        if len(stmts) != 1 or not isinstance(stmts[0], (exp.Select, exp.Union)):
            raise ValueError("EXPLAIN only accepts a single SELECT/UNION statement")
        safe_sql = stmts[0].sql(dialect="postgres")

        async def _op(conn: AsyncConnection) -> Any:
            result = await conn.exec_driver_sql(f"EXPLAIN (FORMAT JSON) {safe_sql}")
            return result.scalar()

        raw_plan = await run_in_rls_transaction(reader_engine, user.allowed_regions, _op)
        return analyze_explain_plan(raw_plan)

    async def optimize_and_explain(
        self,
        validated_sql: str,
        reader_engine: AsyncEngine | None,
        user: UserContext,
    ) -> FinOpsOptimizationResult:
        """Rewrite firewall-approved SQL and compare before/after PostgreSQL EXPLAIN cost plans."""
        optimized_sql, rewrites = self.rewrite_sql(validated_sql)

        if reader_engine is None:
            return FinOpsOptimizationResult(
                original_sql=validated_sql,
                optimized_sql=optimized_sql,
                rewrites_applied=rewrites,
            )

        before_plan = await self.explain_sql(validated_sql, reader_engine, user)
        after_plan = (
            await self.explain_sql(optimized_sql, reader_engine, user)
            if optimized_sql != validated_sql
            else before_plan
        )

        # Capture both runtime Append `Subplans Removed` and planning-time partition elimination.
        planning_pruned = max(0, before_plan.partitions_scanned - after_plan.partitions_scanned)
        subplans_removed = max(after_plan.explicit_subplans_removed, planning_pruned)

        cu_saved_pct = 0.0
        if before_plan.estimated_cu_seconds > 0:
            cu_saved_pct = round(
                max(
                    0.0,
                    (before_plan.estimated_cu_seconds - after_plan.estimated_cu_seconds)
                    / before_plan.estimated_cu_seconds
                    * 100.0,
                ),
                2,
            )

        bytes_saved_pct = 0.0
        if before_plan.leaf_bytes > 0:
            bytes_saved_pct = round(
                max(
                    0.0,
                    (before_plan.leaf_bytes - after_plan.leaf_bytes)
                    / before_plan.leaf_bytes
                    * 100.0,
                ),
                2,
            )

        usd_saved = round(
            max(0.0, before_plan.estimated_usd_per_1k_runs - after_plan.estimated_usd_per_1k_runs),
            4,
        )

        return FinOpsOptimizationResult(
            original_sql=validated_sql,
            optimized_sql=optimized_sql,
            rewrites_applied=rewrites,
            before_plan=before_plan,
            after_plan=after_plan,
            subplans_removed=subplans_removed,
            estimated_cu_saved_pct=cu_saved_pct,
            estimated_bytes_saved_pct=bytes_saved_pct,
            estimated_usd_saved_per_1k_runs=usd_saved,
        )
