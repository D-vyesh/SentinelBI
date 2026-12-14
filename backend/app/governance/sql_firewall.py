"""SQLGlot[c] fail-closed read-only SQL Governance Firewall.

Purpose:
    Enforces deterministic Layer 1 and Layer 2 SQL security controls before any LLM-generated
    query reaches PostgreSQL 18 `EXPLAIN` or execution under `sentinel_reader`.

Responsibilities:
    - Parses PostgreSQL SQL with `sqlglot.parse(sql, read="postgres")` and rejects empty or
      multi-statement payloads (`len(stmts) != 1`).
    - Restricts root expressions strictly to `exp.Select` or `exp.Union` and rejects banned
      DDL/DML/utility AST nodes and dangerous PostgreSQL administrative/side-channel functions.
    - Extracts physical tables accurately via `build_scope(ast)` + `scope.selected_sources`
      (never conflating CTE aliases with physical tables) and enforces schema/table allowlists
      while blocking direct `fact_sales_YYYY_MM` child partition access.
    - Runs `sqlglot.optimizer.qualify.qualify()` to expand `SELECT *` and resolve column
      provenance; blocks PII predicates/expressions and masks (or blocks) projected
      `dim_customers.(full_name|email|phone_number)` columns whenever `user.pii_cleared` is False.
    - Injects or clamps a deterministic `LIMIT 1000` cap on the root query.

Dependencies:
    - `sqlglot[c]`, `pydantic`, `app.governance.personas`, and `app.semantic.loader`.

Integration:
    Invoked by LangGraph node 4 (`firewall_and_finops`) and verified by unit and adversarial
    security test suites (`tests/unit/test_sql_firewall.py`, `tests/security/`).
"""

from __future__ import annotations

import re
from typing import Literal

import sqlglot
from pydantic import BaseModel, ConfigDict, Field
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope, find_all_in_scope

from app.governance.personas import UserContext
from app.semantic.loader import build_catalog_from_sqlalchemy

DEFAULT_MAX_LIMIT = 1000
REDACTED_LITERAL = "***REDACTED***"

_PARTITION_TABLE_RE = re.compile(r"^fact_sales_20\d{2}_\d{2}$", re.IGNORECASE)
_ALLOWED_SCHEMAS: frozenset[str] = frozenset({"", "public"})

_DEFAULT_PII_COLUMNS: dict[str, frozenset[str]] = {
    "dim_customers": frozenset({"full_name", "email", "phone_number"}),
}

_BANNED_NODE_NAMES: tuple[str, ...] = (
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Alter",
    "Create",
    "Copy",
    "Command",
    "Transaction",
    "Commit",
    "Rollback",
    "Set",
    "SetItem",
    "Pragma",
    "LoadData",
    "Grant",
    "Revoke",
    "Merge",
    "TruncateTable",
    "Into",
    "Lock",
    "Call",
    "Execute",
    "Prepare",
    "Block",
    "Dot",
    "XMLTable",
    "JSONTable",
)
_BANNED_AST_NODES: tuple[type[exp.Expr], ...] = tuple(
    cls
    for name in _BANNED_NODE_NAMES
    if isinstance((cls := getattr(exp, name, None)), type) and issubclass(cls, exp.Expr)
)

_BANNED_CAST_TYPES: frozenset[str] = frozenset(
    {
        "regclass",
        "regcollation",
        "regconfig",
        "regdictionary",
        "regnamespace",
        "regoper",
        "regoperator",
        "regproc",
        "regprocedure",
        "regrole",
        "regtype",
    }
)

_BANNED_PG_FUNCTIONS: frozenset[str] = frozenset(
    {
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_ls_waldir",
        "pg_ls_logdir",
        "pg_ls_archive_statusdir",
        "pg_ls_tmpdir",
        "pg_stat_file",
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "dblink_open",
        "lo_import",
        "lo_export",
        "lo_get",
        "lo_put",
        "set_config",
        "current_setting",
        "query_to_xml",
        "query_to_xml_and_xmlschema",
        "query_to_xmlschema",
        "table_to_xml",
        "table_to_xml_and_xmlschema",
        "table_to_xmlschema",
        "schema_to_xml",
        "schema_to_xml_and_xmlschema",
        "schema_to_xmlschema",
        "database_to_xml",
        "database_to_xml_and_xmlschema",
        "database_to_xmlschema",
        "cursor_to_xml",
        "cursor_to_xmlschema",
        "xmltable",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_reload_conf",
        "pg_rotate_logfile",
        "pg_advisory_lock",
        "pg_advisory_lock_shared",
        "pg_advisory_xact_lock",
        "pg_advisory_xact_lock_shared",
        "pg_try_advisory_lock",
        "pg_try_advisory_lock_shared",
        "pg_try_advisory_xact_lock",
        "pg_try_advisory_xact_lock_shared",
        "pg_advisory_unlock",
        "pg_advisory_unlock_all",
        "pg_advisory_unlock_shared",
        "pg_show_all_settings",
        "pg_stat_get_activity",
        "pg_backend_pid",
        "txid_current",
        "inet_server_addr",
        "inet_server_port",
        "inet_client_addr",
        "inet_client_port",
        "version",
        "hashtext",
    }
)

_BANNED_FUNCTION_PREFIXES: tuple[str, ...] = (
    "pg_",
    "lo_",
    "dblink",
    "inet_",
)

_ALLOWED_SQL_FUNCTIONS: frozenset[str] = frozenset(
    {
        # Aggregates & statistics
        "sum",
        "avg",
        "count",
        "min",
        "max",
        "stddev",
        "stddev_samp",
        "stddev_pop",
        "variance",
        "var_samp",
        "var_pop",
        "bool_and",
        "bool_or",
        "percentile_cont",
        "percentile_disc",
        # SQL syntax operators & conditional/null handling
        "cast",
        "try_cast",
        "case",
        "exists",
        "coalesce",
        "nullif",
        "greatest",
        "least",
        "if",
        # Math
        "abs",
        "round",
        "ceil",
        "ceiling",
        "floor",
        "trunc",
        "power",
        "pow",
        "sqrt",
        "ln",
        "log",
        "exp",
        "mod",
        "sign",
        # Date & time
        "extract",
        "date_trunc",
        "timestamptrunc",
        "datetrunc",
        "date_part",
        "to_char",
        "to_date",
        "current_date",
        "current_timestamp",
        "now",
        "age",
        "date",
        "timestamp",
        "time_to_str",
        "ts_or_ds_to_date",
        # Strings
        "lower",
        "upper",
        "trim",
        "ltrim",
        "rtrim",
        "btrim",
        "length",
        "char_length",
        "substring",
        "substr",
        "left",
        "right",
        "concat",
        "concat_ws",
        "replace",
        "split_part",
        "position",
        "strpos",
        "initcap",
        # Window functions
        "row_number",
        "rank",
        "dense_rank",
        "ntile",
        "lag",
        "lead",
        "first_value",
        "last_value",
        "cume_dist",
        "percent_rank",
    }
)


_SQL_SYNTAX_FUNC_NODES: tuple[type[exp.Expr], ...] = (
    exp.Connector,
    exp.Cast,
    exp.TryCast,
    exp.Case,
    exp.If,
    exp.Exists,
)


class FirewallResult(BaseModel):
    """Deterministic verdict returned by `SqlFirewall.validate_and_rewrite`."""

    model_config = ConfigDict(extra="forbid")

    allowed: bool
    original_sql: str
    validated_sql: str | None = None
    physical_tables: list[str] = Field(default_factory=list)
    masked_columns: list[str] = Field(default_factory=list)
    limit_applied: int | None = None
    violation_code: str | None = None
    blocked_reason: str | None = None


def _reject(original_sql: str, code: str, reason: str) -> FirewallResult:
    return FirewallResult(
        allowed=False,
        original_sql=original_sql,
        validated_sql=None,
        violation_code=code,
        blocked_reason=reason,
    )


def _extract_limit_value(limit_node: exp.Limit) -> int | None:
    """Return integer value of a LIMIT expression if it is a simple non-negative integer."""
    expr = limit_node.expression
    if isinstance(expr, exp.Literal) and expr.is_int:
        try:
            return int(expr.this)
        except ValueError:
            return None
    return None


def _enforce_root_limit(ast: exp.Select | exp.Union, max_limit: int) -> int:
    """Inject `LIMIT max_limit` if absent or clamp existing limit to `<= max_limit`."""
    existing_limit = ast.args.get("limit")
    if isinstance(existing_limit, exp.Limit):
        current = _extract_limit_value(existing_limit)
        if current is not None and 0 <= current <= max_limit:
            return current
    ast.set("limit", exp.Limit(expression=exp.Literal.number(max_limit)))
    return max_limit


def _column_is_direct_projection(col_node: exp.Column) -> tuple[bool, exp.Expr, str]:
    """Return `(is_direct, target_node, alias_name)` if `col_node` is a direct SELECT projection."""
    parent = col_node.parent
    if isinstance(parent, exp.Select) and col_node in parent.expressions:
        return True, col_node, col_node.name
    if (
        isinstance(parent, exp.Alias)
        and parent.this is col_node
        and isinstance(parent.parent, exp.Select)
        and parent in parent.parent.expressions
    ):
        return True, parent, parent.alias or col_node.name
    return False, col_node, col_node.name


def _build_redacted_projection(alias_name: str) -> exp.Expr:
    """Construct `CAST('***REDACTED***' AS TEXT) AS <alias_name>`."""
    return exp.alias_(
        exp.cast(
            exp.Literal.string(REDACTED_LITERAL),
            exp.DataType.build("TEXT", dialect="postgres"),
        ),
        alias_name,
    )


class SqlFirewall:
    """Fail-closed SQLGlot[c] read-only governance firewall with scope-accurate PII guards."""

    def __init__(
        self,
        warehouse_schema: dict[str, dict[str, str]],
        *,
        pii_columns: dict[str, frozenset[str]] | None = None,
        default_limit: int = DEFAULT_MAX_LIMIT,
        pii_mode: Literal["mask", "block"] = "mask",
    ) -> None:
        if default_limit <= 0:
            raise ValueError(f"default_limit must be positive, got {default_limit}")
        self._schema: dict[str, object] = {
            tbl.lower(): {col.lower(): dtype for col, dtype in cols.items()}
            for tbl, cols in warehouse_schema.items()
        }
        self._allowed_tables: frozenset[str] = frozenset(self._schema.keys())
        raw_pii = _DEFAULT_PII_COLUMNS if pii_columns is None else pii_columns
        self._pii_columns: dict[str, frozenset[str]] = {
            tbl.lower(): frozenset(c.lower() for c in cols) for tbl, cols in raw_pii.items()
        }
        self._default_limit = default_limit
        self._pii_mode = pii_mode

    @classmethod
    def from_default_catalog(
        cls,
        *,
        default_limit: int = DEFAULT_MAX_LIMIT,
        pii_mode: Literal["mask", "block"] = "mask",
    ) -> SqlFirewall:
        """Instantiate firewall backed by SentinelBI's SQLAlchemy warehouse catalog."""
        schema = build_catalog_from_sqlalchemy().to_sqlglot_schema()
        return cls(schema, default_limit=default_limit, pii_mode=pii_mode)

    def _validate_ast_nodes_and_functions(
        self,
        ast: exp.Expr,
        original_sql: str,
    ) -> FirewallResult | None:
        for node in ast.walk():
            if isinstance(node, _BANNED_AST_NODES):
                return _reject(
                    original_sql,
                    "BANNED_AST_NODE",
                    f"Prohibited SQL AST node '{type(node).__name__}' detected.",
                )
            if isinstance(node, (exp.Cast, exp.TryCast)) and node.to is not None:
                target_type = node.to.sql(dialect="postgres").strip().lower()
                if target_type in _BANNED_CAST_TYPES:
                    return _reject(
                        original_sql,
                        "BANNED_CAST_TYPE",
                        f"Prohibited PostgreSQL catalog OID cast '{target_type}' is not allowed.",
                    )
            if isinstance(node, exp.Join):
                method = str(node.args.get("method") or "").upper()
                if method == "NATURAL" or bool(node.args.get("using")):
                    return _reject(
                        original_sql,
                        "BANNED_JOIN_SYNTAX",
                        "NATURAL JOIN and JOIN ... USING are prohibited; use explicit JOIN ON.",
                    )
            if isinstance(node, (exp.Func, exp.Anonymous)) and not isinstance(
                node, _SQL_SYNTAX_FUNC_NODES
            ):
                sql_name = node.sql_name().lower()
                raw_name = (node.name or "").lower()
                candidates = {c for c in (sql_name, raw_name) if c}
                blocked_fn = candidates & _BANNED_PG_FUNCTIONS
                if blocked_fn:
                    fn_name = sorted(blocked_fn)[0]
                    return _reject(
                        original_sql,
                        "BANNED_FUNCTION",
                        f"Prohibited PostgreSQL function '{fn_name}' is not allowed.",
                    )
                for fn in candidates:
                    if fn.startswith(_BANNED_FUNCTION_PREFIXES) or "_to_xml" in fn:
                        return _reject(
                            original_sql,
                            "BANNED_FUNCTION",
                            f"Prohibited PostgreSQL function '{fn}' is not allowed.",
                        )
                # Enforce fail-closed analytical function allowlist
                if not (candidates & _ALLOWED_SQL_FUNCTIONS):
                    fn_label = raw_name or sql_name or type(node).__name__
                    return _reject(
                        original_sql,
                        "BANNED_FUNCTION",
                        f"Function '{fn_label}' is not in the analytical SQL allowlist.",
                    )
        return None

    def _extract_and_validate_physical_tables(
        self,
        root_scope: Scope,
        original_sql: str,
    ) -> tuple[list[str] | None, FirewallResult | None]:
        physical_tables: set[str] = set()
        for scope in root_scope.traverse():
            for _, (_, source) in scope.selected_sources.items():
                if not isinstance(source, exp.Table):
                    continue
                if source.catalog:
                    return None, _reject(
                        original_sql,
                        "FORBIDDEN_SCHEMA",
                        f"Cross-catalog reference '{source.catalog}' is not allowed.",
                    )
                schema_name = (source.db or "").lower()
                if schema_name not in _ALLOWED_SCHEMAS:
                    return None, _reject(
                        original_sql,
                        "FORBIDDEN_SCHEMA",
                        f"Access to schema '{schema_name}' is prohibited.",
                    )
                table_name = source.name.lower()
                if _PARTITION_TABLE_RE.match(table_name):
                    return None, _reject(
                        original_sql,
                        "DIRECT_PARTITION_ACCESS",
                        f"Direct query against child partition '{table_name}' is prohibited.",
                    )
                if table_name not in self._allowed_tables:
                    return None, _reject(
                        original_sql,
                        "UNKNOWN_TABLE",
                        f"Table '{table_name}' is not in the allowlisted warehouse catalog.",
                    )
                physical_tables.add(table_name)
        return sorted(physical_tables), None

    @staticmethod
    def _collect_scope_alias_map(scope: Scope) -> dict[str, str]:
        """Map table aliases to physical table names across `scope` and ancestor scopes."""
        alias_to_table: dict[str, str] = {}
        chain: list[Scope] = []
        current: Scope | None = scope
        while current is not None:
            chain.append(current)
            current = current.parent
        # Walk outermost -> innermost so inner aliases shadow outer ones accurately.
        for s in reversed(chain):
            for alias, (_, source) in s.selected_sources.items():
                if isinstance(source, exp.Table):
                    alias_to_table[alias.lower()] = source.name.lower()
                else:
                    alias_to_table.pop(alias.lower(), None)
        return alias_to_table

    @staticmethod
    def _iter_scope_columns(scope: Scope) -> list[exp.Column]:
        """Collect all `exp.Column` nodes in `scope` including DISTINCT ON / ORDER BY / external."""
        seen: set[int] = set()
        cols: list[exp.Column] = []
        for col in (
            *find_all_in_scope(scope.expression, exp.Column),
            *scope.columns,
            *scope.external_columns,
        ):
            cid = id(col)
            if cid not in seen:
                seen.add(cid)
                cols.append(col)
        return cols

    def _reject_whole_row_references(
        self,
        q_scope: Scope,
        user: UserContext,
        original_sql: str,
    ) -> FirewallResult | None:
        """Block PostgreSQL composite whole-row references (e.g. `SELECT c`, `CAST(c AS TEXT)`)."""
        table_col_cls = getattr(exp, "TableColumn", None)
        for scope in q_scope.traverse():
            alias_to_table = self._collect_scope_alias_map(scope)

            if isinstance(table_col_cls, type) and issubclass(table_col_cls, exp.Expr):
                for tcol in find_all_in_scope(scope.expression, table_col_cls):
                    ref_name = tcol.name.lower()
                    phys_table = alias_to_table.get(ref_name)
                    if phys_table is None and ref_name in self._allowed_tables:
                        phys_table = ref_name
                    if not user.pii_cleared and phys_table in self._pii_columns:
                        return _reject(
                            original_sql,
                            "PII_UNAUTHORIZED",
                            f"Whole-row reference to PII-bearing table '{phys_table}' "
                            f"is prohibited for persona '{user.persona}'.",
                        )
                    return _reject(
                        original_sql,
                        "UNSAFE_WHOLE_ROW_REF",
                        f"Whole-row composite reference '{tcol.name}' is not allowed; "
                        "select explicit columns instead.",
                    )

            for col_node in self._iter_scope_columns(scope):
                if col_node.table:
                    continue
                col_name = col_node.name.lower()
                phys_table = alias_to_table.get(col_name)
                if phys_table is None and col_name in self._allowed_tables:
                    phys_table = col_name
                if phys_table is not None:
                    if not user.pii_cleared and phys_table in self._pii_columns:
                        return _reject(
                            original_sql,
                            "PII_UNAUTHORIZED",
                            f"Whole-row reference to PII-bearing table '{phys_table}' "
                            f"is prohibited for persona '{user.persona}'.",
                        )
                    return _reject(
                        original_sql,
                        "UNSAFE_WHOLE_ROW_REF",
                        f"Whole-row composite reference '{col_node.name}' is not allowed; "
                        "select explicit columns instead.",
                    )
        return None

    def _enforce_pii_policy(
        self,
        qualified_ast: exp.Expr,
        user: UserContext,
        original_sql: str,
    ) -> tuple[list[str], FirewallResult | None]:
        q_scope = build_scope(qualified_ast)
        if q_scope is None:
            return [], _reject(
                original_sql,
                "SCOPE_ANALYSIS_FAILED",
                "Failed to build qualified SQL scope for PII verification.",
            )

        if whole_row_err := self._reject_whole_row_references(q_scope, user, original_sql):
            return [], whole_row_err

        if user.pii_cleared:
            return [], None

        masked: set[str] = set()
        replacements: list[tuple[exp.Expr, exp.Expr]] = []

        for scope in q_scope.traverse():
            alias_to_table = self._collect_scope_alias_map(scope)
            output_aliases: set[str] = set()
            if isinstance(scope.expression, exp.Select):
                output_aliases = {
                    expr.alias_or_name.lower()
                    for expr in scope.expression.expressions
                    if expr.alias_or_name
                }

            for col_node in self._iter_scope_columns(scope):
                tbl_alias = (col_node.table or "").lower()
                col_name = col_node.name.lower()
                if not tbl_alias:
                    # Only bare `ORDER BY <output_alias>` (outside DISTINCT ON) is safe unqualified.
                    is_bare_order_alias = (
                        isinstance(col_node.parent, exp.Ordered)
                        and col_node.parent.this is col_node
                        and col_name in output_aliases
                        and col_node.find_ancestor(exp.Distinct) is None
                    )
                    if is_bare_order_alias:
                        continue
                    return [], _reject(
                        original_sql,
                        "PII_UNAUTHORIZED",
                        f"Unqualified column '{col_name}' cannot be verified for PII safety.",
                    )
                phys_table = alias_to_table.get(tbl_alias)
                if phys_table is None:
                    continue
                restricted_cols = self._pii_columns.get(phys_table)
                if not restricted_cols or col_name not in restricted_cols:
                    continue

                if self._pii_mode == "block":
                    return [], _reject(
                        original_sql,
                        "PII_UNAUTHORIZED",
                        f"Persona '{user.persona}' lacks pii_cleared authorization for "
                        f"'{phys_table}.{col_name}'.",
                    )

                is_direct, target_node, alias_name = _column_is_direct_projection(col_node)
                if not is_direct:
                    return [], _reject(
                        original_sql,
                        "PII_UNAUTHORIZED",
                        f"Persona '{user.persona}' cannot reference PII column "
                        f"'{phys_table}.{col_name}' in filters, expressions, grouping, or sorting.",
                    )

                masked.add(f"{phys_table}.{col_name}")
                replacements.append((target_node, _build_redacted_projection(alias_name)))

        for target_node, redacted_node in replacements:
            target_node.replace(redacted_node)

        return sorted(masked), None

    def validate_and_rewrite(self, sql: str, user: UserContext) -> FirewallResult:
        """Validate SQL against read-only allowlists, expand stars, guard PII, and cap rows."""
        stripped = (sql or "").strip()
        if not stripped or stripped.replace(";", "").strip() == "":
            return _reject(sql, "EMPTY_SQL", "SQL statement cannot be empty.")

        try:
            stmts = sqlglot.parse(stripped, read="postgres")
        except ParseError as exc:
            return _reject(sql, "PARSE_ERROR", f"SQL syntax error: {exc}")

        non_null_stmts = [s for s in stmts if s is not None]
        if len(non_null_stmts) != 1:
            return _reject(
                sql,
                "MULTI_STATEMENT",
                f"Exactly one SQL statement is permitted (received {len(non_null_stmts)}).",
            )

        ast = non_null_stmts[0]
        if not isinstance(ast, (exp.Select, exp.Union)):
            return _reject(
                sql,
                "NON_READ_ROOT",
                f"Only SELECT/UNION read queries are allowed (got {type(ast).__name__}).",
            )

        if node_err := self._validate_ast_nodes_and_functions(ast, sql):
            return node_err

        root_scope = build_scope(ast)
        if root_scope is None:
            return _reject(sql, "SCOPE_ANALYSIS_FAILED", "Unable to analyze SQL scope.")

        physical_tables, table_err = self._extract_and_validate_physical_tables(root_scope, sql)
        if table_err is not None or physical_tables is None:
            return table_err or _reject(sql, "UNKNOWN_TABLE", "Table verification failed.")

        try:
            qualified_ast = qualify(
                ast.copy(),
                schema=self._schema,
                dialect="postgres",
                validate_qualify_columns=True,
                quote_identifiers=False,
                identify=False,
            )
        except (OptimizeError, SqlglotError) as exc:
            return _reject(
                sql,
                "QUALIFY_ERROR",
                f"SQL column qualification failed against warehouse catalog: {exc}",
            )

        if not isinstance(qualified_ast, (exp.Select, exp.Union)):
            return _reject(
                sql,
                "NON_READ_ROOT",
                f"Qualified query root must be SELECT/UNION (got {type(qualified_ast).__name__}).",
            )

        # Re-verify physical tables after qualify() expansion as defense-in-depth.
        q_root_scope = build_scope(qualified_ast)
        if q_root_scope is None:
            return _reject(sql, "SCOPE_ANALYSIS_FAILED", "Unable to analyze qualified SQL scope.")
        _, post_table_err = self._extract_and_validate_physical_tables(q_root_scope, sql)
        if post_table_err is not None:
            return post_table_err

        masked_columns, pii_err = self._enforce_pii_policy(qualified_ast, user, sql)
        if pii_err is not None:
            return pii_err

        applied_limit = _enforce_root_limit(qualified_ast, self._default_limit)
        validated_sql = qualified_ast.sql(dialect="postgres")

        return FirewallResult(
            allowed=True,
            original_sql=sql,
            validated_sql=validated_sql,
            physical_tables=physical_tables,
            masked_columns=masked_columns,
            limit_applied=applied_limit,
        )
