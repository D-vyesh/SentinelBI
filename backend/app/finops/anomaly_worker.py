"""Rolling 30-day Z-score statistical anomaly detector across (region_code, category).

Purpose:
    Scans SentinelBI's PostgreSQL 18 retail star schema (`fact_sales`, `fact_inventory`,
    `dim_products`) inside verified transaction-local FORCE RLS contexts to detect
    statistically significant FinOps and operational anomalies (`|Z| >= 3.0`), deduplicates
    contiguous anomaly episodes to their peak `|Z|` observation, synthesizes deterministic
    (and optionally LLM-enriched) root-cause narratives, and persists idempotently to
    `anomaly_alerts`.

Responsibilities:
    - Computes rolling observation baselines (`ROWS BETWEEN :window_days PRECEDING AND 1
      PRECEDING`, requiring `>= 5` prior observations) across `(region_code, category)` for:
      1) `gross_margin_pct` (daily sales)
      2) `daily_revenue_usd` (daily sales)
      3) `stockout_rate_pct` (periodic 20-day inventory snapshots)
    - Deduplicates contiguous anomalous observations per `(region_code, category, metric_name)`
      and direction to the peak `|Z|` alert so persistent multi-day shifts stay crisp.
    - Grades severity (`CRITICAL` >= 5.0, `HIGH` >= 4.0, `MEDIUM` >= 3.0, `LOW` otherwise).
    - Persists alerts idempotently inside `run_in_rls_transaction(app_engine, ...)` without
      duplicating rows or violating FORCE RLS `WITH CHECK`.

Dependencies:
    - `pydantic`, `sqlalchemy`, `app.agents.llm.BiLlmClient`, `app.db.session`,
      and `app.governance.personas.UserContext`.

Integration:
    Invoked by `app.api.anomalies` (`POST /api/v1/anomalies/scan`) and tested across unit
    (`tests/unit/test_anomaly_worker.py`) and live Postgres (`tests/integration/`).
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agents.llm import BiLlmClient, DeterministicLocalLlmClient
from app.db.session import normalize_allowed_regions, run_in_rls_transaction
from app.governance.personas import UserContext

logger = logging.getLogger("sentinelbi.finops.anomaly_worker")

DEFAULT_WINDOW_DAYS = 30
DEFAULT_Z_THRESHOLD = 3.0
DEFAULT_MIN_BASELINE_OBS = 5
_STDDEV_FLOOR = 1e-4
_MAX_ABS_Z_SCORE = 9999.999
_MAX_LLM_ENRICHED_ALERTS = 20
_MAX_RAW_ANOMALY_POINTS = 5000
_MAX_PERSISTED_ALERTS = 200

METRIC_GROSS_MARGIN_PCT = "gross_margin_pct"
METRIC_STOCKOUT_RATE_PCT = "stockout_rate_pct"
METRIC_DAILY_REVENUE_USD = "daily_revenue_usd"


class AnomalyAlertItem(BaseModel):
    """Canonical anomaly alert payload shared between worker persistence and REST API."""

    model_config = ConfigDict(extra="forbid")

    alert_id: int
    detected_at: str
    anomaly_date: str
    region_code: str
    metric_name: str
    dimension_label: str
    observed_value: float
    baseline_mean: float
    baseline_stddev: float
    z_score: float
    severity: str
    summary: str
    status: str


class AnomalyScanResult(BaseModel):
    """Structured outcome returned by `AnomalyWorker.scan_and_persist`."""

    model_config = ConfigDict(extra="forbid")

    scanned_regions: list[str]
    window_days: int
    z_threshold: float
    detected_count: int
    persisted_count: int
    anomalies: list[AnomalyAlertItem] = Field(default_factory=list)


class MetricObservation(BaseModel):
    """Single aggregated observation for deterministic Python Z-score evaluation."""

    model_config = ConfigDict(extra="forbid")

    obs_date: date
    region_code: str
    category: str
    metric_name: str
    value: float


class RawAnomalyPoint(BaseModel):
    """Pre-deduplication anomalous observation emitted by SQL or Python rolling scorer."""

    model_config = ConfigDict(extra="forbid")

    obs_date: date
    region_code: str
    category: str
    metric_name: str
    obs_seq: int
    observed_value: float
    baseline_mean: float
    baseline_stddev: float
    z_score: float


SALES_ANOMALY_SQL = text(
    """
    WITH daily_sales AS (
        SELECT
            fs.sale_date AS obs_date,
            fs.region_code AS region_code,
            dp.category AS category,
            (
                SUM(fs.gross_margin)::DOUBLE PRECISION
                / NULLIF(SUM(fs.net_revenue)::DOUBLE PRECISION, 0.0)
            ) * 100.0 AS gross_margin_pct,
            SUM(fs.net_revenue)::DOUBLE PRECISION AS daily_revenue_usd
        FROM fact_sales fs
        JOIN dim_products dp ON dp.product_id = fs.product_id
        GROUP BY fs.sale_date, fs.region_code, dp.category
    ),
    sales_metrics AS (
        SELECT
            obs_date,
            region_code,
            category,
            'gross_margin_pct'::TEXT AS metric_name,
            gross_margin_pct AS metric_value
        FROM daily_sales
        WHERE gross_margin_pct IS NOT NULL
        UNION ALL
        SELECT
            obs_date,
            region_code,
            category,
            'daily_revenue_usd'::TEXT AS metric_name,
            daily_revenue_usd AS metric_value
        FROM daily_sales
        WHERE daily_revenue_usd IS NOT NULL
    ),
    sales_stats AS (
        SELECT
            obs_date,
            region_code,
            category,
            metric_name,
            metric_value AS observed_value,
            ROW_NUMBER() OVER (
                PARTITION BY region_code, category, metric_name
                ORDER BY obs_date ASC
            ) AS obs_seq,
            COUNT(metric_value) OVER rolling_win AS baseline_count,
            AVG(metric_value) OVER rolling_win AS baseline_mean,
            STDDEV_SAMP(metric_value) OVER rolling_win AS baseline_stddev
        FROM sales_metrics
        WINDOW rolling_win AS (
            PARTITION BY region_code, category, metric_name
            ORDER BY obs_date ASC
            ROWS BETWEEN CAST(:window_days AS BIGINT) PRECEDING AND 1 PRECEDING
        )
    ),
    scored_sales AS (
        SELECT
            obs_date,
            region_code,
            category,
            metric_name,
            obs_seq,
            observed_value,
            baseline_mean,
            baseline_stddev,
            CASE
                WHEN baseline_count < CAST(:min_baseline_obs AS BIGINT)
                    OR baseline_mean IS NULL
                    OR baseline_stddev IS NULL
                    THEN NULL
                ELSE (observed_value - baseline_mean)
                    / GREATEST(baseline_stddev, CAST(:min_stddev AS DOUBLE PRECISION))
            END AS z_score
        FROM sales_stats
    )
    SELECT
        obs_date,
        region_code,
        category,
        metric_name,
        obs_seq,
        observed_value,
        baseline_mean,
        baseline_stddev,
        z_score
    FROM scored_sales
    WHERE z_score IS NOT NULL
      AND ABS(z_score) >= CAST(:z_threshold AS DOUBLE PRECISION)
    ORDER BY region_code ASC, category ASC, metric_name ASC, obs_date ASC
    LIMIT CAST(:max_raw_points AS BIGINT)
    """
)

INVENTORY_ANOMALY_SQL = text(
    """
    WITH snapshot_inv AS (
        SELECT
            fi.snapshot_date AS obs_date,
            fi.region_code AS region_code,
            dp.category AS category,
            'stockout_rate_pct'::TEXT AS metric_name,
            AVG(CASE WHEN fi.stockout_flag THEN 100.0 ELSE 0.0 END)::DOUBLE PRECISION
                AS metric_value
        FROM fact_inventory fi
        JOIN dim_products dp ON dp.product_id = fi.product_id
        GROUP BY fi.snapshot_date, fi.region_code, dp.category
    ),
    inv_stats AS (
        SELECT
            obs_date,
            region_code,
            category,
            metric_name,
            metric_value AS observed_value,
            ROW_NUMBER() OVER (
                PARTITION BY region_code, category, metric_name
                ORDER BY obs_date ASC
            ) AS obs_seq,
            COUNT(metric_value) OVER rolling_win AS baseline_count,
            AVG(metric_value) OVER rolling_win AS baseline_mean,
            STDDEV_SAMP(metric_value) OVER rolling_win AS baseline_stddev
        FROM snapshot_inv
        WINDOW rolling_win AS (
            PARTITION BY region_code, category, metric_name
            ORDER BY obs_date ASC
            ROWS BETWEEN CAST(:window_days AS BIGINT) PRECEDING AND 1 PRECEDING
        )
    ),
    scored_inv AS (
        SELECT
            obs_date,
            region_code,
            category,
            metric_name,
            obs_seq,
            observed_value,
            baseline_mean,
            baseline_stddev,
            CASE
                WHEN baseline_count < CAST(:min_baseline_obs AS BIGINT)
                    OR baseline_mean IS NULL
                    OR baseline_stddev IS NULL
                    THEN NULL
                ELSE (observed_value - baseline_mean)
                    / GREATEST(baseline_stddev, CAST(:min_stddev AS DOUBLE PRECISION))
            END AS z_score
        FROM inv_stats
    )
    SELECT
        obs_date,
        region_code,
        category,
        metric_name,
        obs_seq,
        observed_value,
        baseline_mean,
        baseline_stddev,
        z_score
    FROM scored_inv
    WHERE z_score IS NOT NULL
      AND ABS(z_score) >= CAST(:z_threshold AS DOUBLE PRECISION)
    ORDER BY region_code ASC, category ASC, metric_name ASC, obs_date ASC
    LIMIT CAST(:max_raw_points AS BIGINT)
    """
)

_UPDATE_ALERT_SQL = text(
    """
    UPDATE anomaly_alerts
    SET
        detected_at = now(),
        observed_value = :observed_value,
        baseline_mean = :baseline_mean,
        baseline_stddev = :baseline_stddev,
        z_score = :z_score,
        severity = :severity,
        summary = :summary
    WHERE anomaly_date = :anomaly_date
      AND region_code = :region_code
      AND metric_name = :metric_name
      AND dimension_label = :dimension_label
    RETURNING alert_id, detected_at, status
    """
)

_INSERT_ALERT_SQL = text(
    """
    INSERT INTO anomaly_alerts (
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
    )
    VALUES (
        :anomaly_date,
        :region_code,
        :metric_name,
        :dimension_label,
        :observed_value,
        :baseline_mean,
        :baseline_stddev,
        :z_score,
        :severity,
        :summary,
        'OPEN'
    )
    RETURNING alert_id, detected_at, status
    """
)

_DELETE_DUPLICATE_ALERTS_SQL = text(
    """
    DELETE FROM anomaly_alerts
    WHERE alert_id = ANY(CAST(:extra_ids AS BIGINT[]))
    """
)


def format_dimension_label(region_code: str, category: str) -> str:
    """Build canonical `<region_code> / <category>` dimension label."""
    return f"{region_code} / {category}"


def clamp_z_score(z_score: float) -> float:
    """Bound Z-score within `NUMERIC(8, 3)` precision and round to 3 decimal places."""
    bounded = max(-_MAX_ABS_Z_SCORE, min(_MAX_ABS_Z_SCORE, z_score))
    return round(bounded, 3)


def grade_severity(z_score: float) -> str:
    """Map absolute Z-score magnitude to operational severity tier."""
    abs_z = abs(z_score)
    if abs_z >= 5.0:
        return "CRITICAL"
    if abs_z >= 4.0:
        return "HIGH"
    if abs_z >= 3.0:
        return "MEDIUM"
    return "LOW"


def format_iso_date(value: Any) -> str:
    """Normalize a date or ISO date string into `YYYY-MM-DD`."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def format_iso_timestamp(value: Any) -> str:
    """Normalize a datetime or timestamp string into UTC ISO-8601 format."""
    if isinstance(value, datetime):
        dt = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
        return dt.isoformat()
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC).isoformat()
    return str(value)


def build_deterministic_narrative(
    *,
    anomaly_date: date,
    region_code: str,
    category: str,
    metric_name: str,
    observed_value: float,
    baseline_mean: float,
    baseline_stddev: float,
    z_score: float,
    severity: str,
    window_days: int,
) -> str:
    """Build a deterministic FinOps root-cause narrative citing stats and operational drivers."""
    is_increase = z_score >= 0.0
    label = format_dimension_label(region_code, category)
    date_iso = anomaly_date.isoformat()

    if metric_name == METRIC_GROSS_MARGIN_PCT:
        verb = "rebounded" if is_increase else "collapsed"
        driver = (
            "reduced discounting, favorable SKU mix, or post-promo margin normalization"
            if is_increase
            else "elevated promotional discounting, markdown pressure, or unit COGS expansion"
        )
        return (
            f"{label} gross margin {verb} to {observed_value:.2f}% vs {window_days}-obs "
            f"rolling baseline {baseline_mean:.2f}% +/- {baseline_stddev:.2f}% "
            f"(z={z_score:+.2f}, {severity}) on {date_iso}; likely driver: {driver}."
        )

    if metric_name == METRIC_STOCKOUT_RATE_PCT:
        verb = "spiked" if is_increase else "dropped"
        driver = (
            "store replenishment lag, DC fulfillment bottleneck, or demand-driven "
            "safety-stock depletion"
            if is_increase
            else "replenishment catch-up or slower regional sell-through"
        )
        return (
            f"{label} stockout rate {verb} to {observed_value:.2f}% vs {window_days}-obs "
            f"rolling baseline {baseline_mean:.2f}% +/- {baseline_stddev:.2f}% "
            f"(z={z_score:+.2f}, {severity}) on {date_iso}; likely driver: {driver}."
        )

    if metric_name == METRIC_DAILY_REVENUE_USD:
        verb = "surged" if is_increase else "dropped"
        driver = (
            "elevated regional order traffic, promotional pull-forward, or larger basket sizes"
            if is_increase
            else "weaker regional traffic, heavy discounting erosion, or stockout-capped sales"
        )
        return (
            f"{label} daily net revenue {verb} to ${observed_value:,.2f} vs {window_days}-obs "
            f"rolling baseline ${baseline_mean:,.2f} +/- ${baseline_stddev:,.2f} "
            f"(z={z_score:+.2f}, {severity}) on {date_iso}; likely driver: {driver}."
        )

    verb = "spiked" if is_increase else "dropped"
    return (
        f"{label} {metric_name} {verb} to {observed_value:.4f} vs {window_days}-obs "
        f"rolling baseline {baseline_mean:.4f} +/- {baseline_stddev:.4f} "
        f"(z={z_score:+.2f}, {severity}) on {date_iso}."
    )


def compute_rolling_zscore_anomalies(
    observations: Sequence[MetricObservation],
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
    z_threshold: float = DEFAULT_Z_THRESHOLD,
    min_baseline_obs: int = DEFAULT_MIN_BASELINE_OBS,
) -> list[RawAnomalyPoint]:
    """Compute rolling trailing Z-score anomalies in pure Python for deterministic validation.

    Matches the SQL window semantics (`ROWS BETWEEN :window_days PRECEDING AND 1 PRECEDING`
    ordered by `obs_date ASC` per `(region_code, category, metric_name)`).
    """
    if window_days < 2:
        raise ValueError("window_days must be at least 2")
    if z_threshold <= 0.0:
        raise ValueError("z_threshold must be positive")
    if min_baseline_obs < 2:
        raise ValueError("min_baseline_obs must be at least 2")

    grouped: dict[tuple[str, str, str], list[MetricObservation]] = {}
    for obs in observations:
        key = (obs.region_code, obs.category, obs.metric_name)
        grouped.setdefault(key, []).append(obs)

    anomalies: list[RawAnomalyPoint] = []
    for (region_code, category, metric_name), series in sorted(grouped.items()):
        ordered = sorted(series, key=lambda item: item.obs_date)
        values = [item.value for item in ordered]
        for idx, item in enumerate(ordered):
            start = max(0, idx - window_days)
            baseline = values[start:idx]
            n = len(baseline)
            if n < min_baseline_obs:
                continue
            mean = sum(baseline) / n
            variance = sum((v - mean) ** 2 for v in baseline) / (n - 1)
            stddev = variance**0.5
            denom = max(stddev, _STDDEV_FLOOR)
            z_raw = (item.value - mean) / denom
            if abs(z_raw) >= z_threshold:
                anomalies.append(
                    RawAnomalyPoint(
                        obs_date=item.obs_date,
                        region_code=region_code,
                        category=category,
                        metric_name=metric_name,
                        obs_seq=idx + 1,
                        observed_value=round(item.value, 4),
                        baseline_mean=round(mean, 4),
                        baseline_stddev=round(stddev, 4),
                        z_score=clamp_z_score(z_raw),
                    )
                )
    return anomalies


def deduplicate_contiguous_anomalies(
    points: Sequence[RawAnomalyPoint],
) -> list[RawAnomalyPoint]:
    """Collapse contiguous or same-month same-direction anomaly runs per series to peak `|Z|`."""
    if not points:
        return []

    ordered = sorted(
        points,
        key=lambda p: (p.region_code, p.category, p.metric_name, p.obs_seq, p.obs_date),
    )

    episodes: list[RawAnomalyPoint] = []
    current_peak: RawAnomalyPoint | None = None
    prev_point: RawAnomalyPoint | None = None

    for point in ordered:
        same_episode = (
            prev_point is not None
            and point.region_code == prev_point.region_code
            and point.category == prev_point.category
            and point.metric_name == prev_point.metric_name
            and (point.z_score >= 0.0) == (prev_point.z_score >= 0.0)
            and (
                point.obs_seq == prev_point.obs_seq + 1
                or (point.obs_date.year, point.obs_date.month)
                == (prev_point.obs_date.year, prev_point.obs_date.month)
            )
        )
        if same_episode and current_peak is not None:
            if abs(point.z_score) > abs(current_peak.z_score):
                current_peak = point
        else:
            if current_peak is not None:
                episodes.append(current_peak)
            current_peak = point
        prev_point = point

    if current_peak is not None:
        episodes.append(current_peak)

    episodes.sort(
        key=lambda p: (-abs(p.z_score), -p.obs_date.toordinal(), p.region_code, p.metric_name)
    )
    return episodes


def _row_to_raw_point(row: Any) -> RawAnomalyPoint:
    obs_date_raw = row["obs_date"]
    obs_date = (
        obs_date_raw
        if isinstance(obs_date_raw, date) and not isinstance(obs_date_raw, datetime)
        else date.fromisoformat(format_iso_date(obs_date_raw))
    )
    return RawAnomalyPoint(
        obs_date=obs_date,
        region_code=str(row["region_code"]),
        category=str(row["category"]),
        metric_name=str(row["metric_name"]),
        obs_seq=int(row["obs_seq"]),
        observed_value=round(float(row["observed_value"]), 4),
        baseline_mean=round(float(row["baseline_mean"]), 4),
        baseline_stddev=round(float(row["baseline_stddev"]), 4),
        z_score=clamp_z_score(float(row["z_score"])),
    )


class AnomalyWorker:
    """Async statistical anomaly detector and RLS-compliant `anomaly_alerts` persister."""

    def __init__(
        self,
        *,
        window_days: int = DEFAULT_WINDOW_DAYS,
        z_threshold: float = DEFAULT_Z_THRESHOLD,
        min_baseline_obs: int = DEFAULT_MIN_BASELINE_OBS,
        llm_client: BiLlmClient | None = None,
    ) -> None:
        if window_days < 2:
            raise ValueError("window_days must be at least 2")
        if not math.isfinite(z_threshold) or z_threshold <= 0.0:
            raise ValueError("z_threshold must be a finite positive number")
        if min_baseline_obs < 2:
            raise ValueError("min_baseline_obs must be at least 2")
        self._window_days = window_days
        self._z_threshold = z_threshold
        self._min_baseline_obs = min_baseline_obs
        self._llm_client = llm_client

    async def _enrich_summary_with_llm(
        self,
        alert: AnomalyAlertItem,
        semaphore: asyncio.Semaphore,
    ) -> str:
        """Optionally enrich a deterministic root-cause summary via `BiLlmClient`."""
        client = self._llm_client
        if client is None or type(client) is DeterministicLocalLlmClient:
            return alert.summary

        prompt = (
            f"Provide a concise 1-2 sentence FinOps root-cause analysis for this "
            f"{alert.severity} {alert.metric_name} anomaly in {alert.dimension_label} "
            f"on {alert.anomaly_date}."
        )
        columns = [
            "anomaly_date",
            "region_code",
            "metric_name",
            "dimension_label",
            "observed_value",
            "baseline_mean",
            "baseline_stddev",
            "z_score",
            "severity",
        ]
        rows = [
            {
                "anomaly_date": alert.anomaly_date,
                "region_code": alert.region_code,
                "metric_name": alert.metric_name,
                "dimension_label": alert.dimension_label,
                "observed_value": alert.observed_value,
                "baseline_mean": alert.baseline_mean,
                "baseline_stddev": alert.baseline_stddev,
                "z_score": alert.z_score,
                "severity": alert.severity,
            }
        ]
        try:
            async with semaphore:
                viz = await client.synthesize_viz_and_narrative(
                    prompt=prompt,
                    sql="-- rolling 30-observation Z-score statistical anomaly scan",
                    columns=columns,
                    rows=rows,
                    finops_summary=alert.summary,
                )
            narrative = viz.executive_narrative.strip()
            return narrative[:1000] if narrative else alert.summary
        except Exception:
            logger.warning(
                "LLM root-cause enrichment failed for %s (%s); keeping deterministic summary",
                alert.dimension_label,
                alert.metric_name,
                exc_info=True,
            )
            return alert.summary

    async def build_alerts_from_points(
        self,
        points: Sequence[RawAnomalyPoint],
        *,
        window_days: int,
        generate_narratives: bool = False,
    ) -> list[AnomalyAlertItem]:
        """Deduplicate contiguous episodes, grade severity, and synthesize narratives."""
        episodes = deduplicate_contiguous_anomalies(points)
        now_iso = datetime.now(UTC).isoformat()

        alerts: list[AnomalyAlertItem] = []
        for idx, ep in enumerate(episodes, start=1):
            sev = grade_severity(ep.z_score)
            summary = build_deterministic_narrative(
                anomaly_date=ep.obs_date,
                region_code=ep.region_code,
                category=ep.category,
                metric_name=ep.metric_name,
                observed_value=ep.observed_value,
                baseline_mean=ep.baseline_mean,
                baseline_stddev=ep.baseline_stddev,
                z_score=ep.z_score,
                severity=sev,
                window_days=window_days,
            )
            alerts.append(
                AnomalyAlertItem(
                    alert_id=-idx,
                    detected_at=now_iso,
                    anomaly_date=ep.obs_date.isoformat(),
                    region_code=ep.region_code,
                    metric_name=ep.metric_name,
                    dimension_label=format_dimension_label(ep.region_code, ep.category),
                    observed_value=ep.observed_value,
                    baseline_mean=ep.baseline_mean,
                    baseline_stddev=ep.baseline_stddev,
                    z_score=ep.z_score,
                    severity=sev,
                    summary=summary,
                    status="OPEN",
                )
            )

        if len(alerts) > _MAX_PERSISTED_ALERTS:
            alerts = alerts[:_MAX_PERSISTED_ALERTS]

        if generate_narratives and alerts and self._llm_client is not None:
            semaphore = asyncio.Semaphore(4)
            target_count = min(len(alerts), _MAX_LLM_ENRICHED_ALERTS)
            enriched = await asyncio.gather(
                *(self._enrich_summary_with_llm(alerts[i], semaphore) for i in range(target_count))
            )
            for i, new_summary in enumerate(enriched):
                alerts[i] = alerts[i].model_copy(update={"summary": new_summary})

        return alerts

    async def detect(
        self,
        reader_engine: AsyncEngine,
        user: UserContext,
        *,
        z_threshold: float | None = None,
        window_days: int | None = None,
        generate_narratives: bool = False,
    ) -> list[AnomalyAlertItem]:
        """Run rolling Z-score detection inside a verified RLS `sentinel_reader` transaction."""
        eff_window = self._window_days if window_days is None else window_days
        eff_threshold = self._z_threshold if z_threshold is None else z_threshold
        if eff_window < 2:
            raise ValueError("window_days must be at least 2")
        if not math.isfinite(eff_threshold) or eff_threshold <= 0.0:
            raise ValueError("z_threshold must be a finite positive number")

        normalized = normalize_allowed_regions(user.allowed_regions)
        if not normalized:
            return []

        params: dict[str, object] = {
            "window_days": eff_window,
            "min_baseline_obs": self._min_baseline_obs,
            "min_stddev": _STDDEV_FLOOR,
            "z_threshold": eff_threshold,
            "max_raw_points": _MAX_RAW_ANOMALY_POINTS,
        }

        async def _run_queries(conn: AsyncConnection) -> list[RawAnomalyPoint]:
            sales_rows = (await conn.execute(SALES_ANOMALY_SQL, params)).mappings().all()
            inv_rows = (await conn.execute(INVENTORY_ANOMALY_SQL, params)).mappings().all()
            return [_row_to_raw_point(r) for r in (*sales_rows, *inv_rows)]

        raw_points = await run_in_rls_transaction(reader_engine, normalized, _run_queries)
        return await self.build_alerts_from_points(
            raw_points,
            window_days=eff_window,
            generate_narratives=generate_narratives,
        )

    async def persist_alerts(
        self,
        app_engine: AsyncEngine,
        user: UserContext,
        alerts: Sequence[AnomalyAlertItem],
    ) -> list[AnomalyAlertItem]:
        """Idempotently upsert anomaly alerts inside `run_in_rls_transaction(app_engine, ...)`."""
        if not alerts:
            return []

        normalized = normalize_allowed_regions(user.allowed_regions)
        allowed_set = {r for r in normalized.split(",") if r}
        if not allowed_set:
            raise PermissionError("Cannot persist anomaly alerts without allowed RLS regions.")
        for alert in alerts:
            if alert.region_code not in allowed_set:
                raise PermissionError(
                    f"Refusing to persist cross-region alert for {alert.region_code!r}"
                )

        async def _upsert_all(conn: AsyncConnection) -> list[AnomalyAlertItem]:
            persisted: list[AnomalyAlertItem] = []
            for alert in alerts:
                row_params: dict[str, object] = {
                    "anomaly_date": date.fromisoformat(alert.anomaly_date),
                    "region_code": alert.region_code,
                    "metric_name": alert.metric_name,
                    "dimension_label": alert.dimension_label,
                    "observed_value": alert.observed_value,
                    "baseline_mean": alert.baseline_mean,
                    "baseline_stddev": alert.baseline_stddev,
                    "z_score": alert.z_score,
                    "severity": alert.severity,
                    "summary": alert.summary,
                }
                updated = (await conn.execute(_UPDATE_ALERT_SQL, row_params)).mappings().all()
                if updated:
                    primary = updated[0]
                    if len(updated) > 1:
                        extra_ids = [int(r["alert_id"]) for r in updated[1:]]
                        await conn.execute(_DELETE_DUPLICATE_ALERTS_SQL, {"extra_ids": extra_ids})
                    persisted.append(
                        alert.model_copy(
                            update={
                                "alert_id": int(primary["alert_id"]),
                                "detected_at": format_iso_timestamp(primary["detected_at"]),
                                "status": str(primary["status"]),
                            }
                        )
                    )
                else:
                    inserted = (await conn.execute(_INSERT_ALERT_SQL, row_params)).mappings().one()
                    persisted.append(
                        alert.model_copy(
                            update={
                                "alert_id": int(inserted["alert_id"]),
                                "detected_at": format_iso_timestamp(inserted["detected_at"]),
                                "status": str(inserted["status"]),
                            }
                        )
                    )
            return persisted

        return await run_in_rls_transaction(app_engine, normalized, _upsert_all)

    async def scan_and_persist(
        self,
        reader_engine: AsyncEngine,
        app_engine: AsyncEngine | None,
        user: UserContext,
        *,
        z_threshold: float | None = None,
        window_days: int | None = None,
        generate_narratives: bool = False,
        persist: bool = True,
    ) -> AnomalyScanResult:
        """Detect rolling Z-score anomalies under RLS and optionally persist to `anomaly_alerts`."""
        eff_window = self._window_days if window_days is None else window_days
        eff_threshold = self._z_threshold if z_threshold is None else z_threshold
        normalized = normalize_allowed_regions(user.allowed_regions)
        scanned_regions = [r for r in normalized.split(",") if r]

        alerts = await self.detect(
            reader_engine,
            user,
            z_threshold=eff_threshold,
            window_days=eff_window,
            generate_narratives=generate_narratives,
        )

        persisted_count = 0
        if persist and alerts:
            if app_engine is None:
                raise ValueError("app_engine is required when persist=True")
            alerts = await self.persist_alerts(app_engine, user, alerts)
            persisted_count = len(alerts)

        return AnomalyScanResult(
            scanned_regions=scanned_regions,
            window_days=eff_window,
            z_threshold=eff_threshold,
            detected_count=len(alerts),
            persisted_count=persisted_count,
            anomalies=alerts,
        )
