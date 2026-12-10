"""Adversarial PostgreSQL security tests for FORCE RLS, pooled non-leakage, and audit triggers."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import psycopg
import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from alembic import command
from app.audit.ledger import append_audit_entry, verify_audit_chain
from app.audit.schemas import AuditEntryCreate
from app.core.config import Settings, get_settings
from app.db.session import (
    create_admin_engine,
    create_reader_engine,
    run_in_rls_transaction,
    to_asyncpg_url,
    to_psycopg_url,
)

_EPHEMERAL_AUDIT_DB = "sentinelbi_test_audit"


def _swap_db_name(url: str, db_name: str) -> str:
    return make_url(url).set(database=db_name).render_as_string(hide_password=False)


@asynccontextmanager
async def _ephemeral_audit_db(settings: Settings) -> AsyncIterator[tuple[AsyncEngine, AsyncEngine]]:
    """Create an isolated schema-migrated Postgres database for write/tamper audit tests."""
    maint_url = to_psycopg_url(_swap_db_name(settings.resolved_database_admin_url, "postgres"))
    maint_psycopg = maint_url.replace("postgresql+psycopg://", "postgresql://")

    def _provision() -> None:
        with psycopg.connect(maint_psycopg, autocommit=True) as conn:
            conn.execute("DROP DATABASE IF EXISTS sentinelbi_test_audit WITH (FORCE)")
            conn.execute("CREATE DATABASE sentinelbi_test_audit")

        alembic_cfg = Config("alembic.ini")
        ephemeral_admin_psycopg = to_psycopg_url(
            _swap_db_name(settings.resolved_database_admin_url, _EPHEMERAL_AUDIT_DB)
        )
        alembic_cfg.set_main_option("sqlalchemy.url", ephemeral_admin_psycopg)
        command.upgrade(alembic_cfg, "head")

    def _teardown() -> None:
        with psycopg.connect(maint_psycopg, autocommit=True) as conn:
            conn.execute("DROP DATABASE IF EXISTS sentinelbi_test_audit WITH (FORCE)")

    await asyncio.to_thread(_provision)
    app_engine = create_async_engine(
        to_asyncpg_url(_swap_db_name(settings.database_url, _EPHEMERAL_AUDIT_DB)),
        pool_size=6,
        max_overflow=2,
    )
    admin_engine = create_async_engine(
        to_asyncpg_url(_swap_db_name(settings.resolved_database_admin_url, _EPHEMERAL_AUDIT_DB)),
        pool_size=2,
        max_overflow=2,
    )
    try:
        yield app_engine, admin_engine
    finally:
        await app_engine.dispose()
        await admin_engine.dispose()
        await asyncio.to_thread(_teardown)


async def test_sentinel_reader_role_hardening_and_force_rls() -> None:
    """Verify sentinel_reader hardening, FORCE RLS on all regional tables, and audit catalog."""
    settings = get_settings()
    admin_engine = create_admin_engine(settings)
    try:
        async with admin_engine.connect() as conn:
            role_row = (
                (
                    await conn.execute(
                        text(
                            """
                        SELECT rolsuper, rolcreatedb, rolcreaterole, rolbypassrls, rolconfig
                        FROM pg_roles
                        WHERE rolname = 'sentinel_reader'
                        """
                        )
                    )
                )
                .mappings()
                .one()
            )
            assert role_row["rolsuper"] is False
            assert role_row["rolcreatedb"] is False
            assert role_row["rolcreaterole"] is False
            assert role_row["rolbypassrls"] is False
            cfg = " ".join(role_row["rolconfig"] or [])
            assert "default_transaction_read_only=on" in cfg
            assert "plan_cache_mode=force_custom_plan" in cfg
            assert "statement_timeout=8000ms" in cfg

            rls_rows = (
                (
                    await conn.execute(
                        text(
                            """
                        SELECT relname, relrowsecurity, relforcerowsecurity
                        FROM pg_class
                        WHERE relnamespace = 'public'::regnamespace
                          AND relname IN (
                              'fact_sales',
                              'fact_inventory',
                              'dim_stores',
                              'dim_customers',
                              'price_promo_history',
                              'anomaly_alerts',
                              'fact_sales_2025_01'
                          )
                        ORDER BY relname
                        """
                        )
                    )
                )
                .mappings()
                .all()
            )
            assert len(rls_rows) == 7
            for r in rls_rows:
                assert r["relrowsecurity"] is True
                assert r["relforcerowsecurity"] is True

            # Verify primary DB audit.query_ledger ownership, privileges, and ENABLE ALWAYS triggers
            owner_name = await conn.scalar(
                text(
                    """
                    SELECT pg_get_userbyid(relowner)
                    FROM pg_class
                    WHERE oid = 'audit.query_ledger'::regclass
                    """
                )
            )
            assert owner_name == "audit_owner"

            priv_row = (
                (
                    await conn.execute(
                        text(
                            """
                        SELECT
                            has_schema_privilege('sentinel_reader', 'audit', 'USAGE') AS reader_sch,
                            has_table_privilege('sentinel_reader', 'audit.query_ledger', 'SELECT')
                                AS reader_sel,
                            has_table_privilege('sentinel_app', 'audit.query_ledger', 'INSERT')
                                AS app_ins,
                            has_table_privilege('sentinel_app', 'audit.query_ledger', 'UPDATE')
                                AS app_upd,
                            has_table_privilege('sentinel_app', 'audit.query_ledger', 'DELETE')
                                AS app_del,
                            has_table_privilege('sentinel_app', 'audit.query_ledger', 'TRUNCATE')
                                AS app_trunc
                        """
                        )
                    )
                )
                .mappings()
                .one()
            )
            assert priv_row["reader_sch"] is False
            assert priv_row["reader_sel"] is False
            assert priv_row["app_ins"] is True
            assert priv_row["app_upd"] is False
            assert priv_row["app_del"] is False
            assert priv_row["app_trunc"] is False

            triggers = (
                (
                    await conn.execute(
                        text(
                            """
                        SELECT tgname, tgenabled::text AS tgenabled
                        FROM pg_trigger
                        WHERE tgrelid = 'audit.query_ledger'::regclass
                          AND NOT tgisinternal
                        ORDER BY tgname
                        """
                        )
                    )
                )
                .mappings()
                .all()
            )
            trig_map = {t["tgname"]: t["tgenabled"] for t in triggers}
            assert trig_map == {
                "trg_audit_reject_row_mutation": "A",
                "trg_audit_reject_truncate": "A",
            }
    finally:
        await admin_engine.dispose()


async def test_rls_fail_closed_and_direct_partition_denied() -> None:
    """Missing app.allowed_regions returns 0 rows on all RLS tables; partitions are denied."""
    settings = get_settings()
    reader_engine = create_reader_engine(settings)
    try:
        async with reader_engine.connect() as conn:
            queries = (
                text("SELECT COUNT(*) FROM fact_sales"),
                text("SELECT COUNT(*) FROM fact_inventory"),
                text("SELECT COUNT(*) FROM dim_stores"),
                text("SELECT COUNT(*) FROM dim_customers"),
                text("SELECT COUNT(*) FROM price_promo_history"),
                text("SELECT COUNT(*) FROM anomaly_alerts"),
            )
            for q in queries:
                cnt = await conn.scalar(q)
                assert cnt == 0

            with pytest.raises(DBAPIError):
                await conn.execute(text("SELECT COUNT(*) FROM fact_sales_2025_01"))
    finally:
        await reader_engine.dispose()


async def test_rls_pooled_concurrent_isolation_no_cross_region_leakage() -> None:
    """Alternating concurrent Global_VP and APAC_Manager queries over a shared pool never leak."""
    settings = get_settings()
    reader_engine = create_reader_engine(settings, pool_size=2, max_overflow=0)
    try:

        async def fetch_regions(allowed: str) -> set[str]:
            async def _op(conn: AsyncConnection) -> set[str]:
                rows = await conn.scalars(
                    text("SELECT DISTINCT region_code FROM dim_stores ORDER BY region_code")
                )
                return set(rows.all())

            return await run_in_rls_transaction(reader_engine, allowed, _op)

        tasks = [fetch_regions("APAC" if i % 2 == 0 else "APAC,EMEA,NA,LATAM") for i in range(12)]
        results = await asyncio.gather(*tasks)
        for i, regions in enumerate(results):
            if i % 2 == 0:
                assert regions == {"APAC"}
            else:
                assert regions == {"APAC", "EMEA", "NA", "LATAM"}

        # Verify pooled connection checked out afterward without RLS context resets to 0 rows
        async with reader_engine.connect() as raw_conn:
            leaked_count = await raw_conn.scalar(text("SELECT COUNT(*) FROM dim_stores"))
            assert leaked_count == 0
    finally:
        await reader_engine.dispose()


async def test_audit_ledger_rejects_update_delete_and_truncate() -> None:
    """Verify UPDATE, DELETE, and TRUNCATE on audit.query_ledger raise trigger exceptions."""
    settings = get_settings()
    test_secret = secrets.token_hex(32)
    async with _ephemeral_audit_db(settings) as (app_engine, admin_engine):
        entry = AuditEntryCreate(
            persona="APAC_Manager",
            role="regional_manager",
            allowed_regions="APAC",
            pii_cleared=False,
            prompt_hash=hashlib.sha256(b"audit-trigger-test").hexdigest(),
            executed_sql="SELECT COUNT(*) FROM dim_stores",
            status="ALLOWED",
            row_count=1,
            subplans_removed=0,
            metadata={"source": "rls_test"},
        )
        receipt = await append_audit_entry(app_engine, test_secret, entry)
        assert receipt.seq_id == 1

        async with admin_engine.connect() as conn:
            with pytest.raises(DBAPIError, match="append-only"):
                async with conn.begin():
                    await conn.execute(
                        text("UPDATE audit.query_ledger SET status = 'ERROR' WHERE seq_id = :id"),
                        {"id": receipt.seq_id},
                    )
            with pytest.raises(DBAPIError, match="append-only"):
                async with conn.begin():
                    await conn.execute(
                        text("DELETE FROM audit.query_ledger WHERE seq_id = :id"),
                        {"id": receipt.seq_id},
                    )
            with pytest.raises(DBAPIError, match="append-only"):
                async with conn.begin():
                    await conn.execute(text("TRUNCATE TABLE audit.query_ledger"))


async def test_audit_chain_concurrent_append_and_verify() -> None:
    """Concurrent advisory-locked inserts verify cleanly and detect metadata/status tampering."""
    settings = get_settings()
    test_secret = secrets.token_hex(32)
    async with _ephemeral_audit_db(settings) as (app_engine, admin_engine):

        async def write_one(idx: int) -> None:
            entry = AuditEntryCreate(
                persona="Global_VP",
                role="executive",
                allowed_regions="APAC,EMEA,NA,LATAM",
                pii_cleared=True,
                prompt_hash=hashlib.sha256(f"concurrent-{idx}".encode()).hexdigest(),
                executed_sql=f"SELECT {idx}",
                status="ALLOWED",
                row_count=1,
                subplans_removed=0,
                metadata={"worker": idx},
            )
            await append_audit_entry(app_engine, test_secret, entry)

        await asyncio.gather(*(write_one(i) for i in range(6)))
        verification = await verify_audit_chain(app_engine, test_secret)
        assert verification.valid is True
        assert verification.checked_rows == 6
        assert verification.broken_seq_id is None

        # Simulate metadata tampering and invalid-enum tampering in an isolated clone
        async with admin_engine.begin() as aconn:
            await aconn.execute(text("DROP TABLE IF EXISTS public.audit_ledger_verify_clone"))
            await aconn.execute(
                text(
                    "CREATE TABLE public.audit_ledger_verify_clone AS "
                    "SELECT * FROM audit.query_ledger ORDER BY seq_id ASC"
                )
            )
            await aconn.execute(
                text(
                    "UPDATE public.audit_ledger_verify_clone "
                    "SET metadata = '{\"worker\": 999}'::jsonb "
                    "WHERE seq_id = (SELECT MAX(seq_id) FROM public.audit_ledger_verify_clone)"
                )
            )
        tampered_meta = await verify_audit_chain(
            admin_engine, test_secret, table_name="public.audit_ledger_verify_clone"
        )
        assert tampered_meta.valid is False
        assert tampered_meta.broken_seq_id == 6

        async with admin_engine.begin() as aconn:
            await aconn.execute(
                text(
                    "UPDATE public.audit_ledger_verify_clone "
                    "SET status = 'TAMPERED_INVALID' "
                    "WHERE seq_id = (SELECT MAX(seq_id) FROM public.audit_ledger_verify_clone)"
                )
            )
        tampered_status = await verify_audit_chain(
            admin_engine, test_secret, table_name="public.audit_ledger_verify_clone"
        )
        assert tampered_status.valid is False
        assert tampered_status.broken_seq_id == 6

        async with admin_engine.begin() as aconn:
            await aconn.execute(text("DROP TABLE IF EXISTS public.audit_ledger_verify_clone"))
