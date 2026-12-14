"""Live PostgreSQL 18 integration tests for AnomalyWorker detection, persistence, and RLS."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.config import get_settings
from app.db.session import (
    create_admin_engine,
    create_app_engine,
    create_reader_engine,
    run_in_rls_transaction,
)
from app.finops.anomaly_worker import (
    METRIC_DAILY_REVENUE_USD,
    METRIC_GROSS_MARGIN_PCT,
    METRIC_STOCKOUT_RATE_PCT,
    AnomalyWorker,
)
from app.governance.personas import resolve_persona
from app.main import create_app


async def test_live_warehouse_anomaly_scan_persistence_and_rls_isolation() -> None:
    """Scan live 500k sales + 864k inventory, verify all 3 anomalies, idempotency, and RLS."""
    settings = get_settings()
    admin_engine: AsyncEngine = create_admin_engine(settings, pool_size=2, max_overflow=0)

    pre_existing_ids: list[int] = []
    try:
        async with admin_engine.connect() as conn:
            async with conn.begin():
                await conn.execute(
                    text("SELECT set_config('app.allowed_regions', 'APAC,EMEA,NA,LATAM', true)")
                )
                sales_count = int((await conn.scalar(text("SELECT COUNT(*) FROM fact_sales"))) or 0)
                if sales_count < 500_000:
                    pytest.skip("Seeded fact_sales warehouse is not populated in this environment.")
                pre_rows = await conn.scalars(
                    text("SELECT alert_id FROM anomaly_alerts ORDER BY alert_id ASC")
                )
                pre_existing_ids = [int(aid) for aid in pre_rows.all()]
    except (OSError, SQLAlchemyError) as exc:
        await admin_engine.dispose()
        pytest.skip(
            f"Live PostgreSQL warehouse unavailable for integration test: {type(exc).__name__}"
        )

    reader_engine = create_reader_engine(settings, pool_size=4, max_overflow=0)
    app_engine = create_app_engine(settings, pool_size=4, max_overflow=0)

    try:
        vp = resolve_persona("Global_VP")
        apac_mgr = resolve_persona("APAC_Manager")
        emea_analyst = resolve_persona("EMEA_Analyst")

        worker = AnomalyWorker(window_days=30, z_threshold=3.0)

        # 1. Scan & persist across the live warehouse under Global_VP RLS scope
        first_scan = await worker.scan_and_persist(reader_engine, app_engine, vp, persist=True)
        assert first_scan.scanned_regions == ["APAC", "EMEA", "NA", "LATAM"]
        assert first_scan.detected_count >= 15
        assert first_scan.persisted_count == first_scan.detected_count

        apac_nov_margin = [
            a
            for a in first_scan.anomalies
            if a.region_code == "APAC"
            and a.metric_name == METRIC_GROSS_MARGIN_PCT
            and a.anomaly_date.startswith("2026-11")
        ]
        emea_nov_stockout = [
            a
            for a in first_scan.anomalies
            if a.region_code == "EMEA"
            and a.metric_name == METRIC_STOCKOUT_RATE_PCT
            and a.anomaly_date.startswith("2026-11")
        ]
        na_nov_revenue = [
            a
            for a in first_scan.anomalies
            if a.region_code == "NA"
            and a.metric_name == METRIC_DAILY_REVENUE_USD
            and a.anomaly_date.startswith("2026-11")
        ]

        assert len(apac_nov_margin) >= 5
        assert all(a.z_score <= -3.0 and a.severity == "CRITICAL" for a in apac_nov_margin)

        assert len(emea_nov_stockout) >= 5
        assert all(a.z_score >= 3.0 and a.severity == "CRITICAL" for a in emea_nov_stockout)

        assert len(na_nov_revenue) >= 5
        assert all(a.z_score >= 3.0 and a.severity in {"HIGH", "CRITICAL"} for a in na_nov_revenue)

        # 2. Repeat scan -> verify idempotent upsert creates zero duplicate rows
        async def _count_alerts(conn: AsyncConnection) -> int:
            return int((await conn.scalar(text("SELECT COUNT(*) FROM anomaly_alerts"))) or 0)

        count_after_first = await run_in_rls_transaction(
            reader_engine, vp.allowed_regions, _count_alerts
        )
        second_scan = await worker.scan_and_persist(reader_engine, app_engine, vp, persist=True)
        count_after_second = await run_in_rls_transaction(
            reader_engine, vp.allowed_regions, _count_alerts
        )
        assert count_after_second == count_after_first
        assert [a.alert_id for a in second_scan.anomalies] == [
            a.alert_id for a in first_scan.anomalies
        ]

        # 3. Verify strict FORCE RLS isolation per persona via SQL + FastAPI routes
        async def _distinct_regions(conn: AsyncConnection) -> set[str]:
            rows = await conn.scalars(text("SELECT DISTINCT region_code FROM anomaly_alerts"))
            return {str(r) for r in rows.all()}

        assert await run_in_rls_transaction(
            reader_engine, apac_mgr.allowed_regions, _distinct_regions
        ) == {"APAC"}
        assert await run_in_rls_transaction(
            reader_engine, emea_analyst.allowed_regions, _distinct_regions
        ) == {"EMEA"}
        vp_regions = await run_in_rls_transaction(
            reader_engine, vp.allowed_regions, _distinct_regions
        )
        assert {"APAC", "EMEA", "NA"}.issubset(vp_regions)

        test_app = create_app()
        test_app.state.reader_engine = reader_engine
        test_app.state.app_engine = app_engine

        async with AsyncClient(
            transport=ASGITransport(app=test_app),
            base_url="http://testserver",
        ) as client:
            apac_api = await client.get(
                "/api/v1/anomalies",
                params={"limit": 200},
                headers={"x-sentinel-persona": "APAC_Manager"},
            )
            assert apac_api.status_code == 200
            apac_items = apac_api.json()["items"]
            assert len(apac_items) >= 5
            assert {item["region_code"] for item in apac_items} == {"APAC"}

            emea_api = await client.get(
                "/api/v1/anomalies",
                params={"limit": 200},
                headers={"x-sentinel-persona": "EMEA_Analyst"},
            )
            assert emea_api.status_code == 200
            emea_items = emea_api.json()["items"]
            assert len(emea_items) >= 5
            assert {item["region_code"] for item in emea_items} == {"EMEA"}

            vp_api = await client.get(
                "/api/v1/anomalies",
                params={"limit": 200},
                headers={"x-sentinel-persona": "Global_VP"},
            )
            assert vp_api.status_code == 200
            vp_items = vp_api.json()["items"]
            assert {"APAC", "EMEA", "NA"}.issubset({item["region_code"] for item in vp_items})
    finally:
        # Restore exact pre-test rows in anomaly_alerts so seed-count integration tests stay green
        try:
            async with admin_engine.connect() as conn:
                async with conn.begin():
                    await conn.execute(
                        text("SELECT set_config('app.allowed_regions', 'APAC,EMEA,NA,LATAM', true)")
                    )
                    if pre_existing_ids:
                        await conn.execute(
                            text(
                                "DELETE FROM anomaly_alerts "
                                "WHERE NOT (alert_id = ANY(CAST(:pre_ids AS BIGINT[])))"
                            ),
                            {"pre_ids": pre_existing_ids},
                        )
                    else:
                        await conn.execute(text("DELETE FROM anomaly_alerts"))
        finally:
            await reader_engine.dispose()
            await app_engine.dispose()
            await admin_engine.dispose()
