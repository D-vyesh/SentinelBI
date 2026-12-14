"""Governed FinOps anomaly listing and rolling Z-score scan endpoints.

Purpose:
    Exposes `GET /api/v1/anomalies` and `POST /api/v1/anomalies/scan` scoped strictly to
    the authenticated caller's `user.allowed_regions` via PostgreSQL transaction-local
    FORCE Row-Level Security (`run_in_rls_transaction`).

Responsibilities:
    - Lists persisted `anomaly_alerts` ordered by `ABS(z_score) DESC, anomaly_date DESC,
      alert_id DESC` with validated optional filters (`region_code`, `metric_name`, `status`,
      `limit`).
    - Triggers on-demand rolling 30-observation Z-score detection (`AnomalyWorker`) across
      `fact_sales` and `fact_inventory` and optionally persists alerts idempotently under RLS.
    - Sanitizes database connectivity or query failures into HTTP 503 responses without
      leaking secrets or connection URIs.

Dependencies:
    - `fastapi`, `pydantic`, `sqlalchemy`, `app.agents.llm`, `app.core.config`,
      `app.db.session`, `app.finops.anomaly_worker`, and `app.governance.auth`.

Integration:
    Mounted in `app.main` and verified by `tests/unit/test_anomaly_worker.py` and
    `tests/integration/test_anomaly_detection_live.py`.
"""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agents.llm import BiLlmClient, create_llm_client
from app.core.config import get_settings
from app.db.session import create_app_engine, create_reader_engine, run_in_rls_transaction
from app.finops.anomaly_worker import (
    AnomalyAlertItem,
    AnomalyWorker,
    format_iso_date,
    format_iso_timestamp,
)
from app.governance.auth import require_authenticated_user
from app.governance.personas import UserContext

logger = logging.getLogger("sentinelbi.api.anomalies")

router = APIRouter(prefix="/api/v1/anomalies", tags=["anomalies"])


class AnomalyListResponse(BaseModel):
    """Response contract for `GET /api/v1/anomalies`."""

    model_config = ConfigDict(extra="forbid")

    items: list[AnomalyAlertItem]
    total: int
    allowed_regions: str


class AnomalyScanRequest(BaseModel):
    """Optional JSON body for `POST /api/v1/anomalies/scan`."""

    model_config = ConfigDict(extra="forbid")

    z_threshold: float = Field(default=3.0, ge=1.5, le=20.0)
    window_days: int = Field(default=30, ge=7, le=90)
    generate_narratives: bool = False
    persist: bool = True


class AnomalyScanResponse(BaseModel):
    """Response contract for `POST /api/v1/anomalies/scan`."""

    model_config = ConfigDict(extra="forbid")

    scanned_regions: list[str]
    window_days: int
    z_threshold: float
    detected_count: int
    persisted_count: int
    anomalies: list[AnomalyAlertItem]


def _get_or_create_reader_engine(request: Request) -> tuple[AsyncEngine, bool]:
    """Reuse lifespan-managed `reader_engine` when present, or open a short-lived fallback."""
    existing = getattr(request.app.state, "reader_engine", None)
    if existing is not None:
        return existing, False
    return create_reader_engine(get_settings(), pool_size=2, max_overflow=0), True


def _get_or_create_app_engine(request: Request) -> tuple[AsyncEngine, bool]:
    """Reuse lifespan-managed `app_engine` when present, or open a short-lived fallback."""
    existing = getattr(request.app.state, "app_engine", None)
    if existing is not None:
        return existing, False
    return create_app_engine(get_settings(), pool_size=2, max_overflow=0), True


def _resolve_optional_llm(request: Request, *, generate_narratives: bool) -> BiLlmClient | None:
    """Resolve lifespan `BiLlmClient` or fall back to settings only when LLM enrichment is asked."""
    if not generate_narratives:
        return None
    deps = getattr(request.app.state, "pipeline_deps", None)
    if deps is not None and getattr(deps, "llm", None) is not None:
        llm_client: BiLlmClient = deps.llm
        return llm_client
    return create_llm_client(get_settings())


_COUNT_ANOMALIES_SQL = text(
    """
    SELECT COUNT(*)
    FROM anomaly_alerts
    WHERE (CAST(:region_code AS TEXT) IS NULL OR region_code = CAST(:region_code AS TEXT))
      AND (CAST(:metric_name AS TEXT) IS NULL OR metric_name = CAST(:metric_name AS TEXT))
      AND (CAST(:status AS TEXT) IS NULL OR status = CAST(:status AS TEXT))
    """
)

_LIST_ANOMALIES_SQL = text(
    """
    SELECT
        alert_id,
        detected_at,
        anomaly_date,
        region_code,
        metric_name,
        dimension_label,
        observed_value,
        baseline_mean,
        baseline_stddev,
        z_score,
        severity,
        summary,
        status
    FROM anomaly_alerts
    WHERE (CAST(:region_code AS TEXT) IS NULL OR region_code = CAST(:region_code AS TEXT))
      AND (CAST(:metric_name AS TEXT) IS NULL OR metric_name = CAST(:metric_name AS TEXT))
      AND (CAST(:status AS TEXT) IS NULL OR status = CAST(:status AS TEXT))
    ORDER BY ABS(z_score) DESC, anomaly_date DESC, alert_id DESC
    LIMIT :limit
    """
)


@router.get("", response_model=AnomalyListResponse)
async def list_anomalies(
    request: Request,
    user: Annotated[UserContext, Depends(require_authenticated_user)],
    region_code: str | None = Query(default=None, pattern=r"^[A-Z0-9_]{1,16}$"),
    metric_name: str | None = Query(default=None, pattern=r"^[a-z0-9_]{1,64}$"),
    status: Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> AnomalyListResponse:
    """List RLS-scoped statistical anomaly alerts ordered by severity magnitude."""
    reader_engine, owned = _get_or_create_reader_engine(request)
    params: dict[str, object] = {
        "region_code": region_code,
        "metric_name": metric_name,
        "status": status,
        "limit": limit,
    }

    async def _fetch(conn: AsyncConnection) -> tuple[int, list[AnomalyAlertItem]]:
        total = int((await conn.scalar(_COUNT_ANOMALIES_SQL, params)) or 0)
        rows = (await conn.execute(_LIST_ANOMALIES_SQL, params)).mappings().all()
        items = [
            AnomalyAlertItem(
                alert_id=int(row["alert_id"]),
                detected_at=format_iso_timestamp(row["detected_at"]),
                anomaly_date=format_iso_date(row["anomaly_date"]),
                region_code=str(row["region_code"]),
                metric_name=str(row["metric_name"]),
                dimension_label=str(row["dimension_label"]),
                observed_value=float(row["observed_value"]),
                baseline_mean=float(row["baseline_mean"]),
                baseline_stddev=float(row["baseline_stddev"]),
                z_score=float(row["z_score"]),
                severity=str(row["severity"]),
                summary=str(row["summary"]),
                status=str(row["status"]),
            )
            for row in rows
        ]
        return total, items

    try:
        total, items = await run_in_rls_transaction(reader_engine, user.allowed_regions, _fetch)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to list anomaly_alerts under RLS for persona=%s", user.persona)
        raise HTTPException(
            status_code=503,
            detail="Anomaly alerting service is temporarily unavailable.",
        ) from None
    finally:
        if owned:
            await reader_engine.dispose()

    return AnomalyListResponse(
        items=items,
        total=total,
        allowed_regions=user.allowed_regions,
    )


@router.post("/scan", response_model=AnomalyScanResponse)
async def scan_anomalies(
    request: Request,
    user: Annotated[UserContext, Depends(require_authenticated_user)],
    body: Annotated[AnomalyScanRequest | None, Body()] = None,
) -> AnomalyScanResponse:
    """Run rolling Z-score detection across authorized regions and optionally persist alerts."""
    scan_req = body if body is not None else AnomalyScanRequest()
    if scan_req.persist and user.role == "auditor":
        raise HTTPException(
            status_code=403,
            detail=(
                "Read-only auditor role cannot persist anomaly alerts. "
                "Pass persist=false for a read-only preview scan."
            ),
        )

    reader_engine: AsyncEngine | None = None
    reader_owned = False
    app_engine: AsyncEngine | None = None
    app_owned = False

    try:
        reader_engine, reader_owned = _get_or_create_reader_engine(request)
        if scan_req.persist:
            app_engine, app_owned = _get_or_create_app_engine(request)
        llm_client = _resolve_optional_llm(
            request, generate_narratives=scan_req.generate_narratives
        )
        worker = AnomalyWorker(
            window_days=scan_req.window_days,
            z_threshold=scan_req.z_threshold,
            llm_client=llm_client,
        )
        result = await worker.scan_and_persist(
            reader_engine,
            app_engine,
            user,
            z_threshold=scan_req.z_threshold,
            window_days=scan_req.window_days,
            generate_narratives=scan_req.generate_narratives,
            persist=scan_req.persist,
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception(
            "Failed to execute rolling Z-score anomaly scan for persona=%s", user.persona
        )
        raise HTTPException(
            status_code=503,
            detail="Anomaly detection service is temporarily unavailable.",
        ) from None
    finally:
        if reader_owned and reader_engine is not None:
            await reader_engine.dispose()
        if app_owned and app_engine is not None:
            await app_engine.dispose()

    return AnomalyScanResponse(
        scanned_regions=result.scanned_regions,
        window_days=result.window_days,
        z_threshold=result.z_threshold,
        detected_count=result.detected_count,
        persisted_count=result.persisted_count,
        anomalies=result.anomalies,
    )
