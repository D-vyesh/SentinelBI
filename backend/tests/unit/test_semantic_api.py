"""Unit tests for /api/v1/semantic/lint, /lineage, and /export FastAPI endpoints."""

from __future__ import annotations

import json
from typing import Any

import pytest
from httpx import AsyncClient

from app.api import semantic as semantic_api


async def test_semantic_lint_endpoint_passes_with_perfect_score(
    async_client: AsyncClient,
) -> None:
    """Verify GET /api/v1/semantic/lint returns 100/100 across all 5 CertyFAST categories."""
    response = await async_client.get("/api/v1/semantic/lint")
    assert response.status_code == 200
    assert "x-request-id" in response.headers
    payload = response.json()
    assert payload["health_score"] == 100
    assert payload["max_score"] == 100
    assert payload["passed"] is True
    assert payload["error_count"] == 0
    assert payload["warning_count"] == 0
    assert payload["model_count"] == 8
    assert payload["governed_metric_count"] == 10
    assert len(payload["categories"]) == 5
    assert all(cat["score"] == 20 for cat in payload["categories"])
    assert payload["findings"] == []


async def test_semantic_lineage_endpoint_full_and_filtered(
    async_client: AsyncClient,
) -> None:
    """Verify GET /api/v1/semantic/lineage returns full DAG, metric subgraphs, and 404/422."""
    full_resp = await async_client.get("/api/v1/semantic/lineage")
    assert full_resp.status_code == 200
    full_dag = full_resp.json()
    assert len(full_dag["metrics"]) == 10
    assert len(full_dag["nodes"]) > 10
    assert len(full_dag["edges"]) > 10
    assert "fact_sales.net_revenue" in full_dag["column_to_metrics"]

    filtered_resp = await async_client.get(
        "/api/v1/semantic/lineage",
        params={"metric": "gross_margin_pct"},
    )
    assert filtered_resp.status_code == 200
    sub_dag = filtered_resp.json()
    assert list(sub_dag["metrics"].keys()) == ["gross_margin_pct"]
    assert set(sub_dag["metrics"]["gross_margin_pct"]["upstream_columns"]) == {
        "fact_sales.gross_margin",
        "fact_sales.net_revenue",
    }
    assert set(sub_dag["column_to_metrics"].keys()) == {
        "fact_sales.gross_margin",
        "fact_sales.net_revenue",
    }

    missing_resp = await async_client.get(
        "/api/v1/semantic/lineage",
        params={"metric": "nonexistent_metric"},
    )
    assert missing_resp.status_code == 404

    invalid_resp = await async_client.get(
        "/api/v1/semantic/lineage",
        params={"metric": "DROP TABLE fact_sales;"},
    )
    assert invalid_resp.status_code == 422


async def test_semantic_export_endpoint_markdown_and_json(
    async_client: AsyncClient,
) -> None:
    """Verify GET /api/v1/semantic/export supports both Markdown and JSON documentation."""
    md_resp = await async_client.get("/api/v1/semantic/export")
    assert md_resp.status_code == 200
    assert md_resp.headers["content-type"].startswith("text/markdown")
    assert "semantic_governance_report.md" in md_resp.headers["content-disposition"]
    assert "# SentinelBI Semantic Governance Report (CertyFAST)" in md_resp.text
    assert "100 / 100" in md_resp.text
    assert "```mermaid\nerDiagram" in md_resp.text
    assert "```mermaid\nflowchart LR" in md_resp.text
    assert "`yoy_revenue_growth`" in md_resp.text

    json_resp = await async_client.get("/api/v1/semantic/export", params={"format": "json"})
    assert json_resp.status_code == 200
    assert json_resp.headers["content-type"].startswith("application/json")
    assert "semantic_governance_report.json" in json_resp.headers["content-disposition"]
    exported = json.loads(json_resp.text)
    assert exported["health_score"] == 100
    assert exported["governed_metric_count"] == 10
    assert "gross_margin_pct" in exported["lineage_dag"]["metrics"]

    bad_fmt_resp = await async_client.get("/api/v1/semantic/export", params={"format": "xml"})
    assert bad_fmt_resp.status_code == 422


async def test_semantic_live_db_error_returns_sanitized_503(
    async_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify live_db DB failures return sanitized 503 without leaking connection details."""

    async def _boom(_engine: Any) -> Any:
        raise RuntimeError("postgresql://sentinel_reader:super_secret_pw@127.0.0.1:5432/sentinelbi")

    monkeypatch.setattr(semantic_api, "introspect_postgres_catalog", _boom)

    resp = await async_client.get("/api/v1/semantic/lint", params={"live_db": "true"})
    assert resp.status_code == 503
    assert "super_secret_pw" not in resp.text
    assert "postgresql://" not in resp.text
    assert "temporarily unavailable" in resp.json()["detail"].lower()
