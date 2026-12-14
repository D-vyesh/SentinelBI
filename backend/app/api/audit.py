"""Read-only Audit Ledger listing and cryptographic HMAC-SHA256 verification endpoints.

Purpose:
    Exposes `/api/v1/audit/ledger` and `/api/v1/audit/verify` so executives, auditors,
    and automated security gates can inspect execution provenance and verify full chain integrity.

Responsibilities:
    - Lists paginated `audit.query_ledger` rows via `sentinel_app` (`app_engine`), supporting
      optional validated `persona` and `status` filters with strictly parameterized SQL.
    - Runs `verify_audit_chain()` over the full `audit.query_ledger` chain and returns
      `AuditVerificationResult`.
    - Sanitizes database connectivity errors into HTTP 503 responses without leaking secrets.

Dependencies:
    - `fastapi`, `sqlalchemy`, `app.audit.{ledger,schemas}`, `app.core.config`, `app.db.session`.

Integration:
    Mounted in `app.main` and verified by `tests/unit/test_phase3_apis.py` and
    `tests/security/test_phase3_security_boundary.py`.
"""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agents.graph import _resolve_audit_secret
from app.audit.ledger import verify_audit_chain
from app.audit.schemas import AuditVerificationResult
from app.core.config import get_settings
from app.db.session import create_app_engine
from app.governance.auth import require_privileged_auditor
from app.governance.personas import UserContext

logger = logging.getLogger("sentinelbi.api.audit")

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


class AuditLedgerRecord(BaseModel):
    """Single immutable row from `audit.query_ledger`."""

    model_config = ConfigDict(extra="forbid")

    seq_id: int
    entry_id: UUID
    event_ts_utc: str
    persona: str
    role: str
    allowed_regions: str
    pii_cleared: bool
    prompt_hash: str
    executed_sql: str
    status: str
    row_count: int
    subplans_removed: int
    prev_hash: str
    entry_hash: str
    metadata: dict[str, Any]


class AuditLedgerPage(BaseModel):
    """Paginated response envelope for `GET /api/v1/audit/ledger`."""

    model_config = ConfigDict(extra="forbid")

    items: list[AuditLedgerRecord]
    total: int
    limit: int
    offset: int


def _get_or_create_app_engine(request: Request) -> tuple[AsyncEngine, bool]:
    """Reuse lifespan-managed `app_engine` when present, or open a short-lived fallback engine."""
    existing = getattr(request.app.state, "app_engine", None)
    if existing is not None:
        return existing, False
    return create_app_engine(get_settings(), pool_size=2, max_overflow=0), True


_COUNT_LEDGER_SQL = text(
    """
    SELECT COUNT(*)
    FROM audit.query_ledger
    WHERE (CAST(:persona AS TEXT) IS NULL OR persona = CAST(:persona AS TEXT))
      AND (CAST(:status AS TEXT) IS NULL OR status = CAST(:status AS TEXT))
    """
)

_LIST_LEDGER_SQL = text(
    """
    SELECT
        seq_id, entry_id, event_ts_utc, persona, role, allowed_regions,
        pii_cleared, prompt_hash, executed_sql, status, row_count,
        subplans_removed, prev_hash, entry_hash, metadata
    FROM audit.query_ledger
    WHERE (CAST(:persona AS TEXT) IS NULL OR persona = CAST(:persona AS TEXT))
      AND (CAST(:status AS TEXT) IS NULL OR status = CAST(:status AS TEXT))
    ORDER BY seq_id DESC
    LIMIT :limit OFFSET :offset
    """
)


@router.get("/ledger", response_model=AuditLedgerPage)
async def list_audit_ledger(
    request: Request,
    _principal: Annotated[UserContext, Depends(require_privileged_auditor)],
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    persona: str | None = Query(default=None, pattern=r"^[A-Za-z0-9._-]{1,64}$"),
    status: Literal["ALLOWED", "BLOCKED", "CACHED", "ERROR"] | None = Query(default=None),
) -> AuditLedgerPage:
    """Return paginated immutable query execution records from `audit.query_ledger`."""
    engine, owned = _get_or_create_app_engine(request)
    params: dict[str, object] = {
        "limit": limit,
        "offset": offset,
        "persona": persona,
        "status": status,
    }

    try:
        async with engine.connect() as conn:
            total = int((await conn.scalar(_COUNT_LEDGER_SQL, params)) or 0)
            rows = (await conn.execute(_LIST_LEDGER_SQL, params)).mappings().all()
    except Exception:
        logger.exception("Failed to read audit.query_ledger")
        raise HTTPException(
            status_code=503,
            detail="Audit ledger service is temporarily unavailable.",
        ) from None
    finally:
        if owned:
            await engine.dispose()

    items: list[AuditLedgerRecord] = []
    for row in rows:
        raw_meta = row["metadata"]
        parsed_meta = json.loads(raw_meta) if isinstance(raw_meta, str) else (raw_meta or {})
        items.append(
            AuditLedgerRecord(
                seq_id=int(row["seq_id"]),
                entry_id=row["entry_id"],
                event_ts_utc=str(row["event_ts_utc"]),
                persona=str(row["persona"]),
                role=str(row["role"]),
                allowed_regions=str(row["allowed_regions"]),
                pii_cleared=bool(row["pii_cleared"]),
                prompt_hash=str(row["prompt_hash"]),
                executed_sql=str(row["executed_sql"]),
                status=str(row["status"]),
                row_count=int(row["row_count"]),
                subplans_removed=int(row["subplans_removed"]),
                prev_hash=str(row["prev_hash"]),
                entry_hash=str(row["entry_hash"]),
                metadata=dict(parsed_meta),
            )
        )

    return AuditLedgerPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/verify", response_model=AuditVerificationResult)
async def verify_audit_ledger(
    request: Request,
    _principal: Annotated[UserContext, Depends(require_privileged_auditor)],
) -> AuditVerificationResult:
    """Verify full HMAC-SHA256 hash-chain continuity across `audit.query_ledger`."""
    settings = get_settings()
    engine, owned = _get_or_create_app_engine(request)
    try:
        secret = _resolve_audit_secret(settings)
        return await verify_audit_chain(engine, secret)
    except Exception:
        logger.exception("Audit ledger chain verification encountered a database failure")
        raise HTTPException(
            status_code=503,
            detail="Audit chain verification is temporarily unavailable.",
        ) from None
    finally:
        if owned:
            await engine.dispose()
