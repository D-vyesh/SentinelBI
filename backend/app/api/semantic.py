"""FastAPI routes for CertyFAST semantic linting, sqlglot.lineage DAGs, and doc export.

Purpose:
    Exposes read-only HTTP endpoints under `/api/v1/semantic` for semantic governance
    validation, column-to-metric provenance inspection, and Markdown/JSON report export.

Responsibilities:
    - Resolves the warehouse catalog from SQLAlchemy ORM metadata (`live_db=false`) or
      live read-only PostgreSQL introspection via `sentinel_reader` (`live_db=true`).
    - Offloads synchronous YAML loading, CertyFAST linting, and report rendering to worker
      threads via `asyncio.to_thread` to keep the FastAPI event loop non-blocking.
    - Sanitizes live DB introspection failures into HTTP 503 responses without exposing secrets.

Dependencies:
    - `fastapi`, `app.core.config`, `app.db.session`, `app.semantic.{linter,loader,models}`.

Integration:
    Mounted on the FastAPI app in `app.main` and verified by `tests/unit/test_semantic_api.py`
    and `tests/integration/test_semantic_hybrid_retrieval.py`.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from app.db.session import create_reader_engine
from app.governance.auth import require_authenticated_user
from app.governance.personas import UserContext
from app.semantic.linter import (
    CertyFastLinter,
    export_governance_json,
    export_governance_markdown,
)
from app.semantic.loader import (
    build_catalog_from_sqlalchemy,
    introspect_postgres_catalog,
    load_semantic_registry,
)
from app.semantic.models import GovernanceReport, LineageDAG, WarehouseCatalog

logger = logging.getLogger("sentinelbi.api.semantic")

router = APIRouter(prefix="/api/v1/semantic", tags=["semantic"])


def _get_or_create_reader_engine(request: Request) -> tuple[AsyncEngine, bool]:
    """Reuse lifespan-managed `reader_engine` when present, or open a short-lived fallback."""
    existing = getattr(request.app.state, "reader_engine", None)
    if existing is not None:
        return existing, False
    return create_reader_engine(get_settings(), pool_size=2, max_overflow=0), True


async def _resolve_warehouse_catalog(
    request: Request,
    *,
    live_db: bool,
) -> WarehouseCatalog:
    """Load warehouse catalog from SQLAlchemy metadata or live read-only PostgreSQL."""
    if not live_db:
        return await asyncio.to_thread(build_catalog_from_sqlalchemy)

    reader_engine, owned = _get_or_create_reader_engine(request)
    try:
        return await introspect_postgres_catalog(reader_engine)
    except Exception:
        # Log full diagnostics server-side while returning a sanitized 503 to clients.
        logger.exception("Live PostgreSQL catalog introspection failed for semantic API")
        raise HTTPException(
            status_code=503,
            detail="Live warehouse catalog introspection is temporarily unavailable.",
        ) from None
    finally:
        if owned:
            await reader_engine.dispose()


_STATIC_REPORT_CACHE: dict[tuple[str, int], GovernanceReport] = {}


def _semantic_dir_mtime_ns(semantic_dir: Path) -> int:
    """Return latest modification timestamp across semantic YAML files for safe caching."""
    latest = 0
    if semantic_dir.is_dir():
        for path in semantic_dir.rglob("*.yml"):
            try:
                latest = max(latest, path.stat().st_mtime_ns)
            except OSError:
                continue
    return latest


async def prewarm_static_governance_report(semantic_dir: Path) -> None:
    """Populate the in-memory static CertyFAST report cache during worker startup."""
    mtime_ns = await asyncio.to_thread(_semantic_dir_mtime_ns, semantic_dir)
    cache_key = (str(semantic_dir), mtime_ns)
    if cache_key in _STATIC_REPORT_CACHE:
        return

    def _build_sync() -> GovernanceReport:
        warehouse = build_catalog_from_sqlalchemy()
        registry, loader_findings = load_semantic_registry(semantic_dir)
        return CertyFastLinter().lint(registry, warehouse, loader_findings=loader_findings)

    report = await asyncio.to_thread(_build_sync)
    _STATIC_REPORT_CACHE[cache_key] = report


async def _run_governance_report(request: Request, *, live_db: bool) -> GovernanceReport:
    """Load semantic YAML specs and run CertyFAST linting off the async event loop."""
    settings = get_settings()
    if not live_db:
        mtime_ns = await asyncio.to_thread(_semantic_dir_mtime_ns, settings.semantic_dir)
        cache_key = (str(settings.semantic_dir), mtime_ns)
        cached = _STATIC_REPORT_CACHE.get(cache_key)
        if cached is not None:
            return cached

    warehouse = await _resolve_warehouse_catalog(request, live_db=live_db)

    def _lint_sync() -> GovernanceReport:
        registry, loader_findings = load_semantic_registry(settings.semantic_dir)
        return CertyFastLinter().lint(registry, warehouse, loader_findings=loader_findings)

    report = await asyncio.to_thread(_lint_sync)
    if not live_db:
        _STATIC_REPORT_CACHE.clear()
        _STATIC_REPORT_CACHE[cache_key] = report
    return report


def _filter_lineage_for_metric(dag: LineageDAG, metric_name: str) -> LineageDAG:
    """Extract the provenance subgraph for a single governed metric."""
    metric_lin = dag.metrics.get(metric_name)
    if metric_lin is None:
        raise HTTPException(
            status_code=404,
            detail=f"Governed metric '{metric_name}' not found in semantic lineage DAG.",
        )
    allowed_nodes = set(metric_lin.node_ids)
    filtered_nodes = [node for node in dag.nodes if node.node_id in allowed_nodes]
    filtered_edges = [
        edge for edge in dag.edges if edge.source in allowed_nodes and edge.target in allowed_nodes
    ]
    filtered_col_map = {
        col: [metric_name]
        for col, metrics in dag.column_to_metrics.items()
        if metric_name in metrics
    }
    return LineageDAG(
        nodes=filtered_nodes,
        edges=filtered_edges,
        metrics={metric_name: metric_lin},
        column_to_metrics=filtered_col_map,
    )


@router.get("/lint", response_model=GovernanceReport)
async def lint_semantic_layer(
    request: Request,
    _principal: Annotated[UserContext, Depends(require_authenticated_user)],
    live_db: bool = Query(
        default=False,
        description="Introspect live PostgreSQL catalog via sentinel_reader when true.",
    ),
) -> GovernanceReport:
    """Run all five CertyFAST governance validation categories and return the health scorecard."""
    return await _run_governance_report(request, live_db=live_db)


@router.get("/lineage", response_model=LineageDAG)
async def get_semantic_lineage(
    request: Request,
    _principal: Annotated[UserContext, Depends(require_authenticated_user)],
    metric: str | None = Query(
        default=None,
        pattern=r"^[a-z][a-z0-9_]{0,63}$",
        description="Optional governed metric name to filter the column-to-metric DAG.",
    ),
    live_db: bool = Query(
        default=False,
        description="Introspect live PostgreSQL catalog via sentinel_reader when true.",
    ),
) -> LineageDAG:
    """Return the sqlglot.lineage column-to-metric provenance DAG (all metrics or filtered)."""
    report = await _run_governance_report(request, live_db=live_db)
    if metric is not None:
        return _filter_lineage_for_metric(report.lineage_dag, metric)
    return report.lineage_dag


@router.get("/export")
async def export_semantic_docs(
    request: Request,
    _principal: Annotated[UserContext, Depends(require_authenticated_user)],
    export_format: Literal["markdown", "json"] = Query(
        default="markdown",
        alias="format",
        description="Output format: 'markdown' (default) or 'json'.",
    ),
    live_db: bool = Query(
        default=False,
        description="Introspect live PostgreSQL catalog via sentinel_reader when true.",
    ),
) -> Response:
    """Export CertyFAST semantic governance documentation in Markdown or JSON format."""
    report = await _run_governance_report(request, live_db=live_db)
    if export_format == "json":
        content = await asyncio.to_thread(export_governance_json, report)
        return Response(
            content=content,
            media_type="application/json",
            headers={"Content-Disposition": 'inline; filename="semantic_governance_report.json"'},
        )
    content = await asyncio.to_thread(export_governance_markdown, report)
    return Response(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'inline; filename="semantic_governance_report.md"'},
    )
