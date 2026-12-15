"""Async PostgreSQL engines and pool-safe transactional RLS context helpers.

Purpose:
    Provides SQLAlchemy engine builders for admin, app, and least-privilege reader roles,
    along with a pool-safe transactional wrapper for PostgreSQL Row-Level Security (RLS).

Responsibilities:
    - Normalizes PostgreSQL connection URLs across `asyncpg`, `psycopg`, and `libpq` formats.
    - Validates comma-separated RLS region tokens before passing them to PostgreSQL.
    - Executes analytical callbacks inside explicit transactions using transaction-local
      `set_config('app.allowed_regions', ..., true)` with immediate readback verification.

Dependencies:
    - `sqlalchemy.ext.asyncio` (`asyncpg`) and `app.core.config.Settings`.

Integration:
    Used by semantic API routes, indexer/linter CLIs, audit ledger tests, and RLS security
    suites to guarantee zero cross-region leakage across pooled connections.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Awaitable, Callable

from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.config import Settings

_REGION_CODE_RE = re.compile(r"^[A-Z0-9_]{1,16}$")


def _normalize_host(url: URL) -> URL:
    """Avoid Windows 2s IPv6 ::1 fallback timeout when Docker binds IPv4 127.0.0.1."""
    if sys.platform == "win32" and (url.host or "").lower() == "localhost":
        return url.set(host="127.0.0.1")
    return url


def to_asyncpg_url(url: str) -> str:
    """Normalize a PostgreSQL URL for asyncpg (including `sslmode` -> `ssl` translation)."""
    parsed = _normalize_host(make_url(url))
    query = dict(parsed.query)
    if "sslmode" in query:
        sslmode = query.pop("sslmode")
        query.setdefault("ssl", sslmode)
    return parsed.set(drivername="postgresql+asyncpg", query=query).render_as_string(
        hide_password=False
    )


def to_psycopg_url(url: str) -> str:
    """Normalize a PostgreSQL URL for SQLAlchemy psycopg (`ssl` -> `sslmode` translation)."""
    parsed = _normalize_host(make_url(url))
    query = dict(parsed.query)
    if "ssl" in query:
        ssl_val = query.pop("ssl")
        query.setdefault("sslmode", ssl_val)
    return parsed.set(drivername="postgresql+psycopg", query=query).render_as_string(
        hide_password=False
    )


def to_libpq_url(url: str) -> str:
    """Normalize a PostgreSQL URL to `postgresql://` for direct `psycopg.connect`."""
    parsed = _normalize_host(make_url(url))
    query = dict(parsed.query)
    if "ssl" in query:
        ssl_val = query.pop("ssl")
        query.setdefault("sslmode", ssl_val)
    return parsed.set(drivername="postgresql", query=query).render_as_string(hide_password=False)


def normalize_allowed_regions(allowed_regions: str) -> str:
    """Validate and normalize comma-separated region codes for RLS session context."""
    parts = [region.strip() for region in allowed_regions.split(",") if region.strip()]
    for region in parts:
        if not _REGION_CODE_RE.fullmatch(region):
            raise ValueError(f"Invalid region code for RLS context: {region!r}")
    return ",".join(parts)


def _build_async_engine(url: str, *, pool_size: int, max_overflow: int) -> AsyncEngine:
    """Construct an asyncpg SQLAlchemy engine with pre-ping enabled for pool health."""
    return create_async_engine(
        to_asyncpg_url(url),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
    )


def create_admin_engine(
    settings: Settings,
    *,
    pool_size: int = 2,
    max_overflow: int = 2,
) -> AsyncEngine:
    """Create an async engine for migrations, verification, and admin checks."""
    return _build_async_engine(
        settings.resolved_database_admin_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
    )


def create_app_engine(
    settings: Settings,
    *,
    pool_size: int = 10,
    max_overflow: int = 10,
) -> AsyncEngine:
    """Create an async engine bound to the sentinel_app runtime role."""
    return _build_async_engine(
        settings.database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
    )


def create_reader_engine(
    settings: Settings,
    *,
    pool_size: int = 10,
    max_overflow: int = 10,
) -> AsyncEngine:
    """Create an async engine bound to the least-privilege sentinel_reader role."""
    return _build_async_engine(
        settings.database_uri,
        pool_size=pool_size,
        max_overflow=max_overflow,
    )


async def run_in_rls_transaction[T](
    engine: AsyncEngine,
    allowed_regions: str,
    fn: Callable[[AsyncConnection], Awaitable[T]],
) -> T:
    """Execute a query inside an explicit transaction with verified SET LOCAL RLS context."""
    normalized = normalize_allowed_regions(allowed_regions)
    async with engine.connect() as conn:
        async with conn.begin():
            # `is_local=true` scopes `app.allowed_regions` strictly to this transaction so
            # pooled connections automatically reset to fail-closed NULL on return to the pool.
            await conn.execute(
                text("SELECT set_config('app.allowed_regions', :regions, true)"),
                {"regions": normalized},
            )
            # Read back the setting inside the same transaction to fail closed on bind mismatch.
            active = await conn.scalar(
                text("SELECT NULLIF(current_setting('app.allowed_regions', true), '')")
            )
            expected: str | None = normalized if normalized else None
            if active != expected:
                raise RuntimeError(
                    "Transaction RLS context verification failed for app.allowed_regions"
                )
            return await fn(conn)
