"""Unit tests for rolling 30-day Z-score anomaly detection, personas, and /api/v1/anomalies."""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import duckdb
import pyarrow as pa
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agents.llm import DeterministicLocalLlmClient
from app.agents.schemas import VizAndNarrative
from app.api import anomalies as anomalies_api
from app.api.anomalies import AnomalyListResponse, AnomalyScanRequest, AnomalyScanResponse
from app.core.config import Settings
from app.finops.anomaly_worker import (
    INVENTORY_ANOMALY_SQL,
    METRIC_DAILY_REVENUE_USD,
    METRIC_GROSS_MARGIN_PCT,
    METRIC_STOCKOUT_RATE_PCT,
    SALES_ANOMALY_SQL,
    AnomalyAlertItem,
    AnomalyWorker,
    MetricObservation,
    RawAnomalyPoint,
    compute_rolling_zscore_anomalies,
    deduplicate_contiguous_anomalies,
    grade_severity,
)
from app.governance.auth import mint_persona_token
from app.governance.personas import PERSONA_REGISTRY, resolve_persona
from app.main import create_app


def _build_synthetic_observations() -> list[MetricObservation]:
    """Generate deterministic daily sales and 20-day inventory series matching seed.py behavior."""
    observations: list[MetricObservation] = []

    categories = ("Electronics", "Apparel", "Home & Living", "Beauty", "Footwear")
    regions = ("APAC", "EMEA", "NA", "LATAM")

    # 1. Daily sales observations across Oct-Nov 2026 (61 days: 2026-10-01 .. 2026-11-30).
    # Bounded deterministic baseline jitter ensures stationary months stay strictly |Z| < 2.
    start_day = date(2026, 10, 1)
    for day_idx in range(61):
        obs_date = start_day + timedelta(days=day_idx)
        is_nov = obs_date.month == 11
        jitter = ((day_idx % 5) - 2) * 0.5
        for r_idx, region in enumerate(regions):
            for c_idx, category in enumerate(categories):
                cat_shift = (r_idx + c_idx) * 0.1
                # Baseline gross margin ~46%; APAC Nov collapses to ~15.5% (2-10% -> 36-44% disc)
                margin = (
                    15.5 + jitter * 0.6 + cat_shift
                    if (is_nov and region == "APAC")
                    else 46.0 + jitter * 0.8 + cat_shift
                )
                observations.append(
                    MetricObservation(
                        obs_date=obs_date,
                        region_code=region,
                        category=category,
                        metric_name=METRIC_GROSS_MARGIN_PCT,
                        value=margin,
                    )
                )

                # Baseline daily revenue ~$13,500; NA Nov surges to ~$48,000
                revenue = (
                    48_000.0 + jitter * 1_500.0 + cat_shift * 200.0
                    if (is_nov and region == "NA")
                    else 13_500.0 + jitter * 900.0 + cat_shift * 200.0
                )
                observations.append(
                    MetricObservation(
                        obs_date=obs_date,
                        region_code=region,
                        category=category,
                        metric_name=METRIC_DAILY_REVENUE_USD,
                        value=revenue,
                    )
                )

    # 2. Periodic 20-day inventory snapshots (35 snapshots up to 2026-11-21)
    snap_dates = [date(2025, 1, 10) + timedelta(days=i * 20) for i in range(35)]
    for snap_idx, snap_date in enumerate(snap_dates):
        is_nov = snap_date.year == 2026 and snap_date.month == 11
        inv_jitter = ((snap_idx % 5) - 2) * 0.25
        for region in regions:
            for category in categories:
                stockout_pct = (
                    34.0 + inv_jitter if (is_nov and region == "EMEA") else 4.0 + inv_jitter
                )
                observations.append(
                    MetricObservation(
                        obs_date=snap_date,
                        region_code=region,
                        category=category,
                        metric_name=METRIC_STOCKOUT_RATE_PCT,
                        value=max(0.0, stockout_pct),
                    )
                )

    return observations


def _execute_sql_in_duckdb(
    *,
    allowed_regions: set[str],
    window_days: int = 30,
    min_baseline_obs: int = 5,
    min_stddev: float = 1e-4,
    z_threshold: float = 3.0,
) -> list[dict[str, Any]]:
    """Run exact worker SQL window queries against in-memory DuckDB tables matching seed schema."""
    con = duckdb.connect(":memory:")
    con.execute(
        """
        CREATE TABLE dim_products (
            product_id INTEGER PRIMARY KEY,
            category VARCHAR
        );
        """
    )

    categories = ("Electronics", "Apparel", "Home & Living", "Beauty", "Footwear")
    con.executemany(
        "INSERT INTO dim_products VALUES (?, ?)",
        [(idx + 1, cat) for idx, cat in enumerate(categories)],
    )

    sale_ids: list[int] = []
    sale_dates: list[date] = []
    sale_regions: list[str] = []
    sale_pids: list[int] = []
    sale_net_revs: list[float] = []
    sale_margins: list[float] = []
    sale_id = 1
    for day_idx in range(61):
        d = date(2026, 10, 1) + timedelta(days=day_idx)
        is_nov = d.month == 11
        jitter = ((day_idx % 5) - 2) * 0.5
        for region in ("APAC", "EMEA", "NA", "LATAM"):
            if region not in allowed_regions:
                continue
            for pid in range(1, 6):
                net_rev = (
                    48_000.0 + jitter * 1_500.0
                    if (is_nov and region == "NA")
                    else 14_000.0 + jitter * 900.0
                )
                margin_ratio = (
                    0.15 + jitter * 0.004
                    if (is_nov and region == "APAC")
                    else 0.46 + jitter * 0.008
                )
                sale_ids.append(sale_id)
                sale_dates.append(d)
                sale_regions.append(region)
                sale_pids.append(pid)
                sale_net_revs.append(net_rev)
                sale_margins.append(net_rev * margin_ratio)
                sale_id += 1

    sales_arrow = pa.table(
        {
            "sale_id": sale_ids,
            "sale_date": sale_dates,
            "region_code": sale_regions,
            "product_id": sale_pids,
            "net_revenue": sale_net_revs,
            "gross_margin": sale_margins,
        }
    )
    con.register("fact_sales", sales_arrow)

    inv_dates: list[date] = []
    inv_regions: list[str] = []
    inv_pids: list[int] = []
    inv_flags: list[bool] = []
    for i in range(35):
        sd = date(2025, 1, 10) + timedelta(days=i * 20)
        is_nov = sd.year == 2026 and sd.month == 11
        for region in ("APAC", "EMEA", "NA", "LATAM"):
            if region not in allowed_regions:
                continue
            for pid in range(1, 6):
                n_stockouts = 9 if (is_nov and region == "EMEA") else (1 + ((i + pid) % 2))
                for slot in range(25):
                    inv_dates.append(sd)
                    inv_regions.append(region)
                    inv_pids.append(pid)
                    inv_flags.append(slot < n_stockouts)

    inv_arrow = pa.table(
        {
            "snapshot_date": inv_dates,
            "region_code": inv_regions,
            "product_id": inv_pids,
            "stockout_flag": inv_flags,
        }
    )
    con.register("fact_inventory", inv_arrow)

    def _bind(sql_text: str) -> str:
        return (
            sql_text.replace("CAST(:window_days AS BIGINT)", str(window_days))
            .replace("CAST(:min_baseline_obs AS BIGINT)", str(min_baseline_obs))
            .replace("CAST(:min_stddev AS DOUBLE PRECISION)", str(min_stddev))
            .replace("CAST(:z_threshold AS DOUBLE PRECISION)", str(z_threshold))
            .replace("CAST(:max_raw_points AS BIGINT)", "5000")
        )

    rows: list[dict[str, Any]] = []
    for raw_sql in (SALES_ANOMALY_SQL.text, INVENTORY_ANOMALY_SQL.text):
        cursor = con.execute(_bind(raw_sql))
        cols = [desc[0] for desc in cursor.description]
        for tup in cursor.fetchall():
            rows.append(dict(zip(cols, tup, strict=True)))
    con.close()
    return rows


def test_persona_registry_includes_emea_analyst_and_auditor_ro_and_preserves_existing() -> None:
    """Verify EMEA_Analyst and Auditor_RO exist alongside all existing personas."""
    expected_existing = {
        "Global_VP",
        "APAC_Manager",
        "EMEA_Manager",
        "NA_Manager",
        "LATAM_Manager",
        "Compliance_Auditor",
    }
    assert expected_existing.issubset(set(PERSONA_REGISTRY.keys()))

    emea_analyst = resolve_persona("EMEA_Analyst")
    assert emea_analyst.role == "regional_analyst"
    assert emea_analyst.allowed_regions == "EMEA"
    assert emea_analyst.pii_cleared is False

    auditor_ro = resolve_persona("Auditor_RO")
    assert auditor_ro.role == "auditor"
    assert auditor_ro.allowed_regions == "APAC,EMEA,NA,LATAM"
    assert auditor_ro.pii_cleared is False


def test_rolling_zscore_detects_all_three_archetypes_and_zero_stationary_false_positives() -> None:
    """Verify Python rolling 30-obs Z-score detects APAC margin, EMEA stockout, and NA surge."""
    observations = _build_synthetic_observations()
    raw_points = compute_rolling_zscore_anomalies(
        observations,
        window_days=30,
        z_threshold=3.0,
        min_baseline_obs=5,
    )
    episodes = deduplicate_contiguous_anomalies(raw_points)

    apac_margin = [
        e for e in episodes if e.region_code == "APAC" and e.metric_name == METRIC_GROSS_MARGIN_PCT
    ]
    emea_stockout = [
        e for e in episodes if e.region_code == "EMEA" and e.metric_name == METRIC_STOCKOUT_RATE_PCT
    ]
    na_revenue = [
        e for e in episodes if e.region_code == "NA" and e.metric_name == METRIC_DAILY_REVENUE_USD
    ]

    assert len(apac_margin) == 5
    assert all(e.z_score <= -3.0 for e in apac_margin)
    assert all(e.obs_date == date(2026, 11, 1) for e in apac_margin)

    assert len(emea_stockout) == 5
    assert all(e.z_score >= 3.0 for e in emea_stockout)
    # 2026-11-01 and 2026-11-21 are contiguous snapshots and collapse to peak 2026-11-01
    assert all(e.obs_date == date(2026, 11, 1) for e in emea_stockout)

    assert len(na_revenue) == 5
    assert all(e.z_score >= 3.0 for e in na_revenue)
    assert all(e.obs_date == date(2026, 11, 1) for e in na_revenue)

    # Stationary series must produce zero false positives
    stationary_obs: list[MetricObservation] = []
    for day_idx in range(45):
        d = date(2026, 1, 1) + timedelta(days=day_idx)
        val = 45.0 + (0.2 if day_idx % 2 == 0 else -0.2)
        stationary_obs.append(
            MetricObservation(
                obs_date=d,
                region_code="LATAM",
                category="Electronics",
                metric_name=METRIC_GROSS_MARGIN_PCT,
                value=val,
            )
        )
    assert compute_rolling_zscore_anomalies(stationary_obs) == []


async def test_sql_window_queries_execute_accurately_for_all_three_metrics() -> None:
    """Execute actual SALES_ANOMALY_SQL and INVENTORY_ANOMALY_SQL against DuckDB 2.0 tables."""
    sql_rows = _execute_sql_in_duckdb(allowed_regions={"APAC", "EMEA", "NA", "LATAM"})
    worker = AnomalyWorker()

    raw_points = [
        RawAnomalyPoint(
            obs_date=r["obs_date"],
            region_code=r["region_code"],
            category=r["category"],
            metric_name=r["metric_name"],
            obs_seq=int(r["obs_seq"]),
            observed_value=round(float(r["observed_value"]), 4),
            baseline_mean=round(float(r["baseline_mean"]), 4),
            baseline_stddev=round(float(r["baseline_stddev"]), 4),
            z_score=round(float(r["z_score"]), 3),
        )
        for r in sql_rows
    ]
    alerts = await worker.build_alerts_from_points(raw_points, window_days=30)

    apac_margin = [
        a for a in alerts if a.region_code == "APAC" and a.metric_name == METRIC_GROSS_MARGIN_PCT
    ]
    emea_stockout = [
        a for a in alerts if a.region_code == "EMEA" and a.metric_name == METRIC_STOCKOUT_RATE_PCT
    ]
    na_rev = [
        a for a in alerts if a.region_code == "NA" and a.metric_name == METRIC_DAILY_REVENUE_USD
    ]

    assert len(apac_margin) == 5
    assert all(a.z_score <= -3.0 and a.severity == "CRITICAL" for a in apac_margin)
    assert all(a.dimension_label.startswith("APAC / ") for a in apac_margin)
    assert all("collapsed" in a.summary and "z=-" in a.summary for a in apac_margin)

    assert len(emea_stockout) == 5
    assert all(a.z_score >= 3.0 and a.severity == "CRITICAL" for a in emea_stockout)
    assert all(a.dimension_label.startswith("EMEA / ") for a in emea_stockout)

    assert len(na_rev) == 5
    assert all(a.z_score >= 3.0 and a.severity == "CRITICAL" for a in na_rev)
    assert all(a.dimension_label.startswith("NA / ") for a in na_rev)


def test_severity_tiers_and_episode_deduplication() -> None:
    """Verify CRITICAL/HIGH/MEDIUM/LOW grading and contiguous episode peak selection."""
    assert grade_severity(5.0) == "CRITICAL"
    assert grade_severity(-5.25) == "CRITICAL"
    assert grade_severity(4.0) == "HIGH"
    assert grade_severity(-4.999) == "HIGH"
    assert grade_severity(3.0) == "MEDIUM"
    assert grade_severity(-3.5) == "MEDIUM"
    assert grade_severity(2.5) == "LOW"

    pts = [
        RawAnomalyPoint(
            obs_date=date(2026, 11, 1),
            region_code="APAC",
            category="Electronics",
            metric_name=METRIC_GROSS_MARGIN_PCT,
            obs_seq=31,
            observed_value=14.5,
            baseline_mean=46.0,
            baseline_stddev=1.2,
            z_score=-26.25,
        ),
        RawAnomalyPoint(
            obs_date=date(2026, 11, 2),
            region_code="APAC",
            category="Electronics",
            metric_name=METRIC_GROSS_MARGIN_PCT,
            obs_seq=32,
            observed_value=15.0,
            baseline_mean=45.0,
            baseline_stddev=5.2,
            z_score=-5.77,
        ),
        RawAnomalyPoint(
            obs_date=date(2026, 12, 1),
            region_code="APAC",
            category="Electronics",
            metric_name=METRIC_GROSS_MARGIN_PCT,
            obs_seq=61,
            observed_value=46.0,
            baseline_mean=15.5,
            baseline_stddev=1.5,
            z_score=20.33,
        ),
    ]
    deduped = deduplicate_contiguous_anomalies(pts)
    assert len(deduped) == 2
    assert deduped[0].obs_date == date(2026, 11, 1)
    assert deduped[0].z_score == -26.25
    assert deduped[1].obs_date == date(2026, 12, 1)


async def test_llm_narrative_enrichment_and_safe_fallback() -> None:
    """Verify optional BiLlmClient enrichment succeeds and falls back cleanly on error."""
    point = RawAnomalyPoint(
        obs_date=date(2026, 11, 1),
        region_code="APAC",
        category="Electronics",
        metric_name=METRIC_GROSS_MARGIN_PCT,
        obs_seq=31,
        observed_value=14.78,
        baseline_mean=46.24,
        baseline_stddev=0.95,
        z_score=-33.07,
    )

    good_llm = MagicMock(spec=DeterministicLocalLlmClient)
    good_llm.synthesize_viz_and_narrative = AsyncMock(
        return_value=VizAndNarrative(
            chart_type="kpi_card",
            title="APAC Margin",
            executive_narrative="LLM Root Cause: November promo depth cut APAC Electronics margin.",
        )
    )
    enriched = await AnomalyWorker(llm_client=good_llm).build_alerts_from_points(
        [point], window_days=30, generate_narratives=True
    )
    assert len(enriched) == 1
    assert enriched[0].summary.startswith("LLM Root Cause:")
    good_llm.synthesize_viz_and_narrative.assert_awaited_once()

    failing_llm = MagicMock(spec=DeterministicLocalLlmClient)
    failing_llm.synthesize_viz_and_narrative = AsyncMock(
        side_effect=RuntimeError("Foundry endpoint unavailable")
    )
    fallback = await AnomalyWorker(llm_client=failing_llm).build_alerts_from_points(
        [point], window_days=30, generate_narratives=True
    )
    assert len(fallback) == 1
    assert "APAC / Electronics gross margin collapsed to 14.78%" in fallback[0].summary
    assert "z=-33.07" in fallback[0].summary


async def test_worker_persist_idempotency_and_cross_region_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify worker persistence updates in place under RLS and refuses cross-region writes."""
    stored: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    next_id = 1

    class _FakeConn:
        async def execute(self, stmt: Any, params: dict[str, Any]) -> Any:
            nonlocal next_id
            sql_str = str(stmt)
            res = MagicMock()
            if "UPDATE anomaly_alerts" in sql_str:
                key = (
                    params["anomaly_date"].isoformat(),
                    params["region_code"],
                    params["metric_name"],
                    params["dimension_label"],
                )
                if key in stored:
                    stored[key].update(
                        {
                            "observed_value": params["observed_value"],
                            "z_score": params["z_score"],
                            "summary": params["summary"],
                        }
                    )
                    res.mappings.return_value.all.return_value = [stored[key]]
                else:
                    res.mappings.return_value.all.return_value = []
                return res
            if "INSERT INTO anomaly_alerts" in sql_str:
                key = (
                    params["anomaly_date"].isoformat(),
                    params["region_code"],
                    params["metric_name"],
                    params["dimension_label"],
                )
                row = {
                    "alert_id": next_id,
                    "detected_at": datetime(2026, 11, 2, 12, 0, tzinfo=UTC),
                    "status": "OPEN",
                }
                next_id += 1
                stored[key] = row
                res.mappings.return_value.one.return_value = row
                return res
            raise AssertionError(f"Unexpected SQL: {sql_str}")

    async def _fake_rls(
        _engine: AsyncEngine,
        _allowed_regions: str,
        fn: Callable[[AsyncConnection], Awaitable[Any]],
    ) -> Any:
        return await fn(_FakeConn())  # type: ignore[arg-type]

    monkeypatch.setattr("app.finops.anomaly_worker.run_in_rls_transaction", _fake_rls)

    worker = AnomalyWorker()
    apac_user = resolve_persona("APAC_Manager")
    alert = AnomalyAlertItem(
        alert_id=-1,
        detected_at="2026-11-02T12:00:00+00:00",
        anomaly_date="2026-11-01",
        region_code="APAC",
        metric_name=METRIC_GROSS_MARGIN_PCT,
        dimension_label="APAC / Electronics",
        observed_value=14.78,
        baseline_mean=46.24,
        baseline_stddev=0.95,
        z_score=-33.07,
        severity="CRITICAL",
        summary="Initial summary",
        status="OPEN",
    )

    dummy_engine = MagicMock(spec=AsyncEngine)
    first = await worker.persist_alerts(dummy_engine, apac_user, [alert])
    assert len(first) == 1
    assert first[0].alert_id == 1

    # Repeated persistence updates same row in place without creating duplicates
    second = await worker.persist_alerts(
        dummy_engine, apac_user, [alert.model_copy(update={"summary": "Updated summary"})]
    )
    assert len(second) == 1
    assert second[0].alert_id == 1
    assert second[0].summary == "Updated summary"
    assert len(stored) == 1

    # Cross-region persistence is blocked fail-closed
    emea_alert = alert.model_copy(
        update={"region_code": "EMEA", "dimension_label": "EMEA / Electronics"}
    )
    with pytest.raises(PermissionError, match="cross-region"):
        await worker.persist_alerts(dummy_engine, apac_user, [emea_alert])


def test_anomaly_schemas_enforce_extra_forbid() -> None:
    """Verify strict extra='forbid' on all anomaly request and response Pydantic contracts."""
    with pytest.raises(ValidationError):
        AnomalyScanRequest.model_validate({"z_threshold": 3.0, "allowed_regions": "APAC,EMEA"})

    with pytest.raises(ValidationError):
        AnomalyAlertItem.model_validate(
            {
                "alert_id": 1,
                "detected_at": "2026-11-01T00:00:00+00:00",
                "anomaly_date": "2026-11-01",
                "region_code": "APAC",
                "metric_name": "gross_margin_pct",
                "dimension_label": "APAC / Electronics",
                "observed_value": 15.0,
                "baseline_mean": 46.0,
                "baseline_stddev": 1.0,
                "z_score": -31.0,
                "severity": "CRITICAL",
                "summary": "Drop",
                "status": "OPEN",
                "extra_leak": "forbidden",
            }
        )

    with pytest.raises(ValidationError):
        AnomalyListResponse.model_validate(
            {"items": [], "total": 0, "allowed_regions": "APAC", "extra": 1}
        )

    with pytest.raises(ValidationError):
        AnomalyScanResponse.model_validate(
            {
                "scanned_regions": ["APAC"],
                "window_days": 30,
                "z_threshold": 3.0,
                "detected_count": 0,
                "persisted_count": 0,
                "anomalies": [],
                "extra": 1,
            }
        )


async def test_anomalies_api_endpoints_rls_auth_validation_and_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test GET /api/v1/anomalies and POST /api/v1/anomalies/scan end-to-end with RLS & auth."""
    in_memory_alerts: list[dict[str, Any]] = [
        {
            "alert_id": 101,
            "detected_at": datetime(2026, 11, 2, 0, 0, tzinfo=UTC),
            "anomaly_date": date(2026, 11, 1),
            "region_code": "EMEA",
            "metric_name": METRIC_STOCKOUT_RATE_PCT,
            "dimension_label": "EMEA / Electronics",
            "observed_value": 34.17,
            "baseline_mean": 4.16,
            "baseline_stddev": 0.45,
            "z_score": 66.689,
            "severity": "CRITICAL",
            "summary": "EMEA / Electronics stockout rate spiked.",
            "status": "OPEN",
        },
        {
            "alert_id": 102,
            "detected_at": datetime(2026, 11, 2, 0, 0, tzinfo=UTC),
            "anomaly_date": date(2026, 11, 1),
            "region_code": "APAC",
            "metric_name": METRIC_GROSS_MARGIN_PCT,
            "dimension_label": "APAC / Electronics",
            "observed_value": 14.78,
            "baseline_mean": 46.24,
            "baseline_stddev": 0.95,
            "z_score": -33.07,
            "severity": "CRITICAL",
            "summary": "APAC / Electronics gross margin collapsed.",
            "status": "OPEN",
        },
    ]

    class _FakeApiConn:
        def __init__(self, allowed_regions: set[str]) -> None:
            self._allowed = allowed_regions

        async def scalar(self, _stmt: Any, params: dict[str, Any]) -> int:
            return len(self._filter_alerts(params))

        async def execute(self, stmt: Any, params: dict[str, Any]) -> Any:
            sql_str = str(stmt)
            res = MagicMock()
            if "FROM anomaly_alerts" in sql_str and "ORDER BY ABS(z_score)" in sql_str:
                rows = sorted(
                    self._filter_alerts(params),
                    key=lambda r: (
                        -abs(r["z_score"]),
                        -r["anomaly_date"].toordinal(),
                        -r["alert_id"],
                    ),
                )[: int(params["limit"])]
                res.mappings.return_value.all.return_value = rows
                return res
            if "FROM fact_sales" in sql_str:
                rows = [
                    r
                    for r in _execute_sql_in_duckdb(allowed_regions=self._allowed)
                    if r["metric_name"] != METRIC_STOCKOUT_RATE_PCT
                ]
                res.mappings.return_value.all.return_value = rows
                return res
            if "FROM fact_inventory" in sql_str:
                rows = [
                    r
                    for r in _execute_sql_in_duckdb(allowed_regions=self._allowed)
                    if r["metric_name"] == METRIC_STOCKOUT_RATE_PCT
                ]
                res.mappings.return_value.all.return_value = rows
                return res
            if "UPDATE anomaly_alerts" in sql_str:
                res.mappings.return_value.all.return_value = []
                return res
            if "INSERT INTO anomaly_alerts" in sql_str:
                assert params["region_code"] in self._allowed
                row = {
                    "alert_id": len(in_memory_alerts) + 200,
                    "detected_at": datetime(2026, 11, 2, 1, 0, tzinfo=UTC),
                    "anomaly_date": params["anomaly_date"],
                    "region_code": params["region_code"],
                    "metric_name": params["metric_name"],
                    "dimension_label": params["dimension_label"],
                    "observed_value": params["observed_value"],
                    "baseline_mean": params["baseline_mean"],
                    "baseline_stddev": params["baseline_stddev"],
                    "z_score": params["z_score"],
                    "severity": params["severity"],
                    "summary": params["summary"],
                    "status": "OPEN",
                }
                in_memory_alerts.append(row)
                res.mappings.return_value.one.return_value = row
                return res
            raise AssertionError(f"Unexpected SQL: {sql_str}")

        def _filter_alerts(self, params: dict[str, Any]) -> list[dict[str, Any]]:
            return [
                r
                for r in in_memory_alerts
                if r["region_code"] in self._allowed
                and (params["region_code"] is None or r["region_code"] == params["region_code"])
                and (params["metric_name"] is None or r["metric_name"] == params["metric_name"])
                and (params["status"] is None or r["status"] == params["status"])
            ]

    async def _fake_rls(
        _engine: AsyncEngine,
        allowed_regions: str,
        fn: Callable[[AsyncConnection], Awaitable[Any]],
    ) -> Any:
        allowed_set = {r.strip() for r in allowed_regions.split(",") if r.strip()}
        return await fn(_FakeApiConn(allowed_set))  # type: ignore[arg-type]

    monkeypatch.setattr(anomalies_api, "run_in_rls_transaction", _fake_rls)
    monkeypatch.setattr("app.finops.anomaly_worker.run_in_rls_transaction", _fake_rls)

    test_app = create_app()
    test_app.state.reader_engine = MagicMock(spec=AsyncEngine)
    test_app.state.app_engine = MagicMock(spec=AsyncEngine)

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        # 1. EMEA_Analyst only sees EMEA alerts (RLS blocks APAC)
        emea_resp = await client.get(
            "/api/v1/anomalies",
            headers={"x-sentinel-persona": "EMEA_Analyst"},
        )
        assert emea_resp.status_code == 200
        emea_data = emea_resp.json()
        assert emea_data["allowed_regions"] == "EMEA"
        assert emea_data["total"] == 1
        assert [item["region_code"] for item in emea_data["items"]] == ["EMEA"]

        # Querying another region under EMEA_Analyst returns 0 items due to RLS
        cross_resp = await client.get(
            "/api/v1/anomalies",
            params={"region_code": "APAC"},
            headers={"x-sentinel-persona": "EMEA_Analyst"},
        )
        assert cross_resp.status_code == 200
        assert cross_resp.json()["total"] == 0
        assert cross_resp.json()["items"] == []

        # 2. Auditor_RO sees all 4 regions ordered by ABS(z_score) DESC
        auditor_resp = await client.get(
            "/api/v1/anomalies",
            headers={"x-sentinel-persona": "Auditor_RO"},
        )
        assert auditor_resp.status_code == 200
        auditor_data = auditor_resp.json()
        assert auditor_data["total"] == 2
        assert auditor_data["items"][0]["region_code"] == "EMEA"
        assert auditor_data["items"][1]["region_code"] == "APAC"

        # Invalid query parameters are rejected with 422
        assert (
            await client.get("/api/v1/anomalies", params={"region_code": "apac;drop"})
        ).status_code == 422
        assert (
            await client.get("/api/v1/anomalies", params={"status": "INVALID"})
        ).status_code == 422
        assert (await client.get("/api/v1/anomalies", params={"limit": 0})).status_code == 422

        # 3. POST /api/v1/anomalies/scan works with omitted body (defaults) under EMEA_Analyst
        scan_default_resp = await client.post(
            "/api/v1/anomalies/scan",
            headers={"x-sentinel-persona": "EMEA_Analyst"},
        )
        assert scan_default_resp.status_code == 200
        scan_default_data = scan_default_resp.json()
        assert scan_default_data["scanned_regions"] == ["EMEA"]
        assert scan_default_data["window_days"] == 30
        assert scan_default_data["z_threshold"] == 3.0
        assert scan_default_data["detected_count"] == 5
        assert scan_default_data["persisted_count"] == 5
        assert all(a["region_code"] == "EMEA" for a in scan_default_data["anomalies"])

        # POST /api/v1/anomalies/scan with persist=False previews without DB writes
        preview_resp = await client.post(
            "/api/v1/anomalies/scan",
            json={"z_threshold": 3.0, "window_days": 30, "persist": False},
            headers={"x-sentinel-persona": "Auditor_RO"},
        )
        assert preview_resp.status_code == 200
        preview_data = preview_resp.json()
        assert preview_data["persisted_count"] == 0
        assert preview_data["detected_count"] >= 15
        assert {a["region_code"] for a in preview_data["anomalies"]}.issuperset(
            {"APAC", "EMEA", "NA"}
        )

        # Read-only auditor MUST be blocked (HTTP 403) from persisting alerts (default or explicit)
        auditor_default_scan = await client.post(
            "/api/v1/anomalies/scan",
            headers={"x-sentinel-persona": "Auditor_RO"},
        )
        assert auditor_default_scan.status_code == 403

        auditor_persist_scan = await client.post(
            "/api/v1/anomalies/scan",
            json={"z_threshold": 3.0, "window_days": 30, "persist": True},
            headers={"x-sentinel-persona": "Auditor_RO"},
        )
        assert auditor_persist_scan.status_code == 403

        # Extra body fields fail closed with 422
        bad_scan = await client.post(
            "/api/v1/anomalies/scan",
            json={"z_threshold": 3.0, "allowed_regions": "APAC,EMEA,NA,LATAM"},
        )
        assert bad_scan.status_code == 422

    # 4. Enforce bearer token auth when require_api_auth=True
    auth_secret = secrets.token_hex(32)
    audit_secret = secrets.token_hex(32)
    secured = Settings(
        environment="development",
        require_api_auth=True,
        api_auth_secret=auth_secret,
        audit_hmac_secret=audit_secret,
    )
    monkeypatch.setattr("app.governance.auth.get_settings", lambda: secured)

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        assert (await client.get("/api/v1/anomalies")).status_code == 401
        assert (await client.post("/api/v1/anomalies/scan")).status_code == 401

        emea_tok = mint_persona_token("EMEA_Analyst", auth_secret)
        auditor_tok = mint_persona_token("Auditor_RO", auth_secret)
        assert (
            await client.get("/api/v1/anomalies", headers={"Authorization": f"Bearer {emea_tok}"})
        ).status_code == 200
        assert (
            await client.post(
                "/api/v1/anomalies/scan",
                json={"persist": False},
                headers={"Authorization": f"Bearer {auditor_tok}"},
            )
        ).status_code == 200
        assert (
            await client.post(
                "/api/v1/anomalies/scan",
                json={"persist": True},
                headers={"Authorization": f"Bearer {auditor_tok}"},
            )
        ).status_code == 403

    # 5. DB errors sanitize to HTTP 503 without leaking secrets
    monkeypatch.setattr("app.governance.auth.get_settings", lambda: Settings())

    async def _db_boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("postgresql://sentinel_reader:top_secret_pw@127.0.0.1:5432/sentinelbi")

    monkeypatch.setattr(anomalies_api, "run_in_rls_transaction", _db_boom)
    monkeypatch.setattr("app.finops.anomaly_worker.run_in_rls_transaction", _db_boom)

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        r_list_err = await client.get("/api/v1/anomalies")
        assert r_list_err.status_code == 503
        assert "top_secret_pw" not in r_list_err.text
        assert "postgresql://" not in r_list_err.text

        r_scan_err = await client.post("/api/v1/anomalies/scan")
        assert r_scan_err.status_code == 503
        assert "top_secret_pw" not in r_scan_err.text
        assert "postgresql://" not in r_scan_err.text


def test_worker_rejects_non_finite_z_threshold() -> None:
    """Verify NaN and Infinity z_threshold values fail closed with ValueError."""
    for bad_val in (float("nan"), float("inf"), float("-inf"), 0.0, -3.0):
        with pytest.raises(ValueError, match="z_threshold"):
            AnomalyWorker(z_threshold=bad_val)


async def test_worker_persist_cleans_up_duplicate_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify persist_alerts deletes extra duplicate alert_ids when UPDATE returns >1 row."""
    deleted_ids: list[int] = []

    class _DupFakeConn:
        async def execute(self, stmt: Any, params: dict[str, Any]) -> Any:
            sql_str = str(stmt)
            res = MagicMock()
            if "UPDATE anomaly_alerts" in sql_str:
                res.mappings.return_value.all.return_value = [
                    {
                        "alert_id": 10,
                        "detected_at": datetime(2026, 11, 2, 12, 0, tzinfo=UTC),
                        "status": "OPEN",
                    },
                    {
                        "alert_id": 11,
                        "detected_at": datetime(2026, 11, 2, 12, 0, tzinfo=UTC),
                        "status": "OPEN",
                    },
                ]
                return res
            if "DELETE FROM anomaly_alerts" in sql_str:
                deleted_ids.extend(int(i) for i in params["extra_ids"])
                return res
            raise AssertionError(f"Unexpected SQL: {sql_str}")

    async def _fake_rls(
        _engine: AsyncEngine,
        _allowed_regions: str,
        fn: Callable[[AsyncConnection], Awaitable[Any]],
    ) -> Any:
        return await fn(_DupFakeConn())  # type: ignore[arg-type]

    monkeypatch.setattr("app.finops.anomaly_worker.run_in_rls_transaction", _fake_rls)

    worker = AnomalyWorker()
    apac_user = resolve_persona("APAC_Manager")
    alert = AnomalyAlertItem(
        alert_id=-1,
        detected_at="2026-11-02T12:00:00+00:00",
        anomaly_date="2026-11-01",
        region_code="APAC",
        metric_name=METRIC_GROSS_MARGIN_PCT,
        dimension_label="APAC / Electronics",
        observed_value=14.78,
        baseline_mean=46.24,
        baseline_stddev=0.95,
        z_score=-33.07,
        severity="CRITICAL",
        summary="Duplicate cleanup check",
        status="OPEN",
    )
    persisted = await worker.persist_alerts(MagicMock(), apac_user, [alert])
    assert len(persisted) == 1
    assert persisted[0].alert_id == 10
    assert deleted_ids == [11]
