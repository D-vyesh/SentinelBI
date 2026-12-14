"""Alembic migration environment for SentinelBI.

Purpose:
    Configures offline and online SQLAlchemy migration execution against `Base.metadata`.

Responsibilities:
    - Resolves the synchronous `psycopg` admin URL from Alembic CLI options or `Settings`.
    - Enables `include_schemas=True` so both `public` and `audit` schemas are tracked.

Dependencies:
    - `alembic.context`, `app.core.config.get_settings`, `app.db.models.Base`, `app.db.session`.

Integration:
    Invoked by `alembic upgrade head` and ephemeral test DB setup in `tests/security`.
"""

from __future__ import annotations

from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection, create_engine

from alembic import context
from app.core.config import get_settings
from app.db.models import Base
from app.db.session import to_psycopg_url

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _migration_url() -> str:
    override = config.get_main_option("sqlalchemy.url")
    if override:
        return to_psycopg_url(override)
    settings = get_settings()
    return to_psycopg_url(settings.resolved_database_admin_url)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    context.configure(
        url=_migration_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Execute migrations against an open SQLAlchemy connection."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    connectable = create_engine(
        _migration_url(),
        poolclass=pool.NullPool,
    )
    try:
        with connectable.connect() as connection:
            do_run_migrations(connection)
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
