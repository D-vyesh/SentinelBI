"""Async PostgreSQL engines and pool-safe transactional RLS context helpers."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.config import Settings

_REGION_CODE_RE = re.compile(r"^[A-Z0-9_]{1,16}$")


def to_asyncpg_url(url: str) -> str:
    """Normalize a PostgreSQL URL to use the asyncpg driver."""
    parsed = make_url(url)
    return parsed.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)


def to_psycopg_url(url: str) -> str:
    """Normalize a PostgreSQL URL to use the synchronous psycopg driver."""
    parsed = make_url(url)
    return parsed.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)


def normalize_allowed_regions(allowed_regions: str) -> str:
    """Validate and normalize comma-separated region codes for RLS session context."""
    parts = [region.strip() for region in allowed_regions.split(",") if region.strip()]
    for region in parts:
        if not _REGION_CODE_RE.fullmatch(region):
            raise ValueError(f"Invalid region code for RLS context: {region!r}")
    return ",".join(parts)


def create_admin_engine(
    settings: Settings,
    *,
    pool_size: int = 2,
    max_overflow: int = 2,
) -> AsyncEngine:
    """Create an async engine for migrations, verification, and admin checks."""
    return create_async_engine(
        to_asyncpg_url(settings.resolved_database_admin_url),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
    )


def create_app_engine(
    settings: Settings,
    *,
    pool_size: int = 5,
    max_overflow: int = 5,
) -> AsyncEngine:
    """Create an async engine bound to the sentinel_app runtime role."""
    return create_async_engine(
        to_asyncpg_url(settings.database_url),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
    )


def create_reader_engine(
    settings: Settings,
    *,
    pool_size: int = 10,
    max_overflow: int = 10,
) -> AsyncEngine:
    """Create an async engine bound to the least-privilege sentinel_reader role."""
    return create_async_engine(
        to_asyncpg_url(settings.database_uri),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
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
            await conn.execute(
                text("SELECT set_config('app.allowed_regions', :regions, true)"),
                {"regions": normalized},
            )
            active = await conn.scalar(
                text("SELECT NULLIF(current_setting('app.allowed_regions', true), '')")
            )
            expected: str | None = normalized if normalized else None
            if active != expected:
                raise RuntimeError(
                    "Transaction RLS context verification failed for app.allowed_regions"
                )
            return await fn(conn)
