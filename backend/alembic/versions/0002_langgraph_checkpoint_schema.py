"""Dedicated schema for LangGraph AsyncPostgresSaver checkpoints.

Purpose:
    Creates the isolated `langgraph` schema owned by `sentinel_app` and revokes all access
    from `PUBLIC` and `sentinel_reader` so `AsyncPostgresSaver.setup()` runs cleanly on
    startup without granting `sentinel_app` `CREATE` privileges on `public`.

Revision ID: 0002_langgraph_checkpoint_schema
Revises: 0001_phase1_warehouse
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_langgraph_checkpoint_schema"
down_revision: str | Sequence[str] | None = "0001_phase1_warehouse"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS langgraph AUTHORIZATION sentinel_app")
    op.execute("REVOKE ALL ON SCHEMA langgraph FROM PUBLIC, sentinel_reader")
    op.execute("GRANT USAGE, CREATE ON SCHEMA langgraph TO sentinel_app")


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS langgraph CASCADE")
