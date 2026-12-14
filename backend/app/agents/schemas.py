"""Strict Pydantic v2 structured output schemas and deterministic ECharts builder for LangGraph.

Purpose:
    Defines `extra="forbid"` schemas consumed via `method="json_schema", strict=True` by the
    NL2SQL and visualization nodes, and deterministically compiles `VizAndNarrative` specs into
    valid Apache ECharts 6 option dicts.

Responsibilities:
    - Enforces strict JSON-schema contracts (`IntentDecision`, `SqlDraft`, `VizAndNarrative`).
    - Translates relational query rows into safe Apache ECharts options (`line`, `bar`,
      `stacked_bar`, `scatter`, `table`, `kpi_card`) without LLM-authored JS callbacks.

Dependencies:
    - `pydantic`.

Integration:
    Shared across `app.agents.llm`, `app.agents.graph`, and `app.api.chat`.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class IntentDecision(BaseModel):
    """Structured output for node 1 intent classification."""

    model_config = ConfigDict(extra="forbid")

    intent: Literal["analytics", "anomaly_drilldown", "metadata_help", "out_of_scope"]
    needs_sql: bool
    metric_hints: list[str] = Field(default_factory=list)
    rationale: str


class SqlDraft(BaseModel):
    """Structured output for node 3 NL2SQL compilation."""

    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=1)
    explanation: str
    used_metrics: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class VizAndNarrative(BaseModel):
    """Structured output for node 6 chart specification and executive narrative."""

    model_config = ConfigDict(extra="forbid")

    chart_type: Literal["line", "bar", "stacked_bar", "scatter", "table", "kpi_card"]
    title: str
    x_field: str | None = None
    y_fields: list[str] = Field(default_factory=list)
    series_field: str | None = None
    executive_narrative: str


def _is_numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _infer_fields(
    columns: list[str],
    rows: list[dict[str, Any]],
    requested_x: str | None,
    requested_y: list[str],
) -> tuple[str | None, list[str]]:
    """Resolve valid x and numeric y fields present in the actual result columns."""
    col_set = set(columns)
    sample = rows[0] if rows else {}

    x_field = requested_x if (requested_x and requested_x in col_set) else None
    y_fields = [c for c in requested_y if c in col_set]

    if not y_fields:
        y_fields = [c for c in columns if _is_numeric(sample.get(c))]
    if x_field is None:
        non_num = [c for c in columns if c not in y_fields]
        x_field = non_num[0] if non_num else (columns[0] if columns else None)

    return x_field, y_fields


def build_echarts_option(
    viz: VizAndNarrative,
    columns: list[str],
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministically compile `VizAndNarrative` + query rows into an Apache ECharts option."""
    if not rows or not columns or viz.chart_type == "table":
        return {
            "title": {"text": viz.title},
            "tooltip": {"trigger": "item"},
            "xAxis": {"type": "category", "data": []},
            "yAxis": {"type": "value"},
            "series": [],
        }

    x_field, y_fields = _infer_fields(columns, rows, viz.x_field, viz.y_fields)
    if not y_fields:
        return {
            "title": {"text": viz.title},
            "tooltip": {"trigger": "item"},
            "xAxis": {"type": "category", "data": []},
            "yAxis": {"type": "value"},
            "series": [],
        }

    if viz.chart_type == "kpi_card":
        primary_col = y_fields[0]
        raw_val = rows[0].get(primary_col, 0)
        num_val = float(raw_val) if _is_numeric(raw_val) else 0.0
        return {
            "title": {"text": viz.title},
            "series": [
                {
                    "type": "gauge",
                    "name": primary_col,
                    "data": [{"value": round(num_val, 2), "name": primary_col}],
                }
            ],
        }

    if viz.chart_type == "scatter" and len(y_fields) >= 2:
        x_col, y_col = y_fields[0], y_fields[1]
        pts = [
            [
                float(r[x_col]) if _is_numeric(r.get(x_col)) else 0.0,
                float(r[y_col]) if _is_numeric(r.get(y_col)) else 0.0,
            ]
            for r in rows
        ]
        return {
            "title": {"text": viz.title},
            "tooltip": {"trigger": "item"},
            "xAxis": {"type": "value", "name": x_col},
            "yAxis": {"type": "value", "name": y_col},
            "series": [{"name": f"{x_col} vs {y_col}", "type": "scatter", "data": pts}],
        }

    categories = [
        str(r.get(x_field, idx)) if x_field is not None else str(idx) for idx, r in enumerate(rows)
    ]
    echart_type = "line" if viz.chart_type == "line" else "bar"
    stack_name = "total" if viz.chart_type == "stacked_bar" else None

    series: list[dict[str, Any]] = []
    for y_col in y_fields:
        item: dict[str, Any] = {
            "name": y_col,
            "type": echart_type,
            "data": [round(float(r[y_col]), 4) if _is_numeric(r.get(y_col)) else 0.0 for r in rows],
        }
        if stack_name:
            item["stack"] = stack_name
        if echart_type == "line":
            item["smooth"] = True
        series.append(item)

    return {
        "title": {"text": viz.title},
        "tooltip": {"trigger": "axis"},
        "legend": {"show": len(series) > 1},
        "grid": {"left": 56, "right": 24, "top": 40, "bottom": 36},
        "xAxis": {"type": "category", "data": categories},
        "yAxis": {"type": "value"},
        "series": series,
    }
