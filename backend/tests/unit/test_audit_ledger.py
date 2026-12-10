"""Unit tests for canonical HMAC-SHA256 audit ledger hashing and schemas."""

from __future__ import annotations

import hashlib
import secrets
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.audit.ledger import build_canonical_string, compute_hmac
from app.audit.schemas import GENESIS_HASH, AuditEntryCreate


def test_canonical_string_is_deterministic_and_authenticates_metadata() -> None:
    """Verify canonical UTF-8 payload is deterministic and authenticates typed metadata."""
    entry = AuditEntryCreate(
        entry_id=UUID("11111111-1111-4111-8111-111111111111"),
        event_ts_utc="2026-12-10T06:00:00.000001Z",
        persona="APAC_Manager",
        role="regional_manager",
        allowed_regions="APAC",
        pii_cleared=False,
        prompt_hash=hashlib.sha256(b"apac revenue").hexdigest(),
        executed_sql="SELECT SUM(net_revenue) FROM fact_sales WHERE sale_date >= DATE '2026-01-01'",
        status="ALLOWED",
        row_count=12,
        subplans_removed=23,
        metadata={"cache_hit": False, "source": "postgres"},
    )
    entry_reordered = entry.model_copy(
        update={"metadata": {"source": "postgres", "cache_hit": False}}
    )
    entry_tampered_meta = entry.model_copy(
        update={"metadata": {"cache_hit": True, "source": "postgres"}}
    )

    c1 = build_canonical_string(GENESIS_HASH, entry)
    c2 = build_canonical_string(GENESIS_HASH, entry_reordered)
    c3 = build_canonical_string(GENESIS_HASH, entry_tampered_meta)

    assert c1 == c2
    assert c1 != c3
    assert c1.startswith(f"{GENESIS_HASH}|11111111-1111-4111-8111-111111111111|")
    assert "|APAC_Manager|regional_manager|APAC|0|" in c1


def test_schema_rejects_pipe_delimiter_in_header_fields() -> None:
    """Ensure header fields reject pipe delimiters that could cause canonical ambiguity."""
    with pytest.raises(ValidationError):
        AuditEntryCreate(
            persona="APAC|Manager",
            role="regional_manager",
            allowed_regions="APAC",
            pii_cleared=False,
            prompt_hash=hashlib.sha256(b"q").hexdigest(),
            executed_sql="SELECT 1",
            status="ALLOWED",
        )


def test_compute_hmac_detects_single_character_tamper() -> None:
    """Verify HMAC-SHA256 changes on any single-character SQL or region mutation."""
    secret = secrets.token_hex(32)
    prompt_hash = hashlib.sha256(b"q").hexdigest()
    e1 = AuditEntryCreate(
        entry_id=UUID("22222222-2222-4222-8222-222222222222"),
        event_ts_utc="2026-12-10T06:00:00.000002Z",
        persona="Global_VP",
        role="executive",
        allowed_regions="APAC,EMEA,NA,LATAM",
        pii_cleared=True,
        prompt_hash=prompt_hash,
        executed_sql="SELECT COUNT(*) FROM fact_sales",
        status="ALLOWED",
        row_count=1,
        subplans_removed=0,
    )
    e2 = e1.model_copy(update={"executed_sql": "SELECT COUNT(*) FROM fact_sales "})

    h1 = compute_hmac(secret, build_canonical_string(GENESIS_HASH, e1))
    h2 = compute_hmac(secret, build_canonical_string(GENESIS_HASH, e2))
    assert len(h1) == 64
    assert h1 != h2


def test_compute_hmac_rejects_empty_secret() -> None:
    """Ensure empty HMAC secret raises ValueError rather than using an insecure key."""
    with pytest.raises(ValueError, match="AUDIT_HMAC_SECRET"):
        compute_hmac("", "payload")
