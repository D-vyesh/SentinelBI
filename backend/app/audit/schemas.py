"""Pydantic v2 contracts for the tamper-evident audit ledger.

Purpose:
    Defines validated input/output models for appending rows to `audit.query_ledger` and
    reporting full hash-chain verification results.

Responsibilities:
    - Enforces strict character-set constraints on header fields (`persona`, `role`,
      `allowed_regions`, `event_ts_utc`, `prompt_hash`) so canonical pipe-delimited HMAC
      inputs remain unambiguous.
    - Provides `AuditEntryCreate`, `AuditReceipt`, and `AuditVerificationResult`.

Dependencies:
    - `pydantic.BaseModel` and `uuid`.

Integration:
    Shared between `app.audit.ledger` and unit/security audit verification tests.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator

GENESIS_HASH = "0" * 64

# Reject `|` and control chars in header fields so pipe-joined HMAC payloads stay unambiguous.
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SAFE_REGIONS_RE = re.compile(r"^[A-Za-z0-9_,]{0,128}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_UTC_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")


def utc_now_iso() -> str:
    """Return canonical microsecond-precision UTC ISO-8601 timestamp."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class AuditEntryCreate(BaseModel):
    """Input payload for appending an immutable audit ledger row."""

    entry_id: UUID = Field(default_factory=uuid4)
    event_ts_utc: str = Field(default_factory=utc_now_iso)
    persona: str = Field(min_length=1, max_length=64)
    role: str = Field(min_length=1, max_length=64)
    allowed_regions: str = Field(max_length=128)
    pii_cleared: bool
    prompt_hash: str = Field(min_length=64, max_length=64)
    executed_sql: str
    status: Literal["ALLOWED", "BLOCKED", "CACHED", "ERROR"]
    row_count: int = Field(default=0, ge=0)
    subplans_removed: int = Field(default=0, ge=0)
    metadata: dict[str, str | int | bool | None] = Field(default_factory=dict)

    @field_validator("event_ts_utc")
    @classmethod
    def _validate_ts(cls, value: str) -> str:
        if not _UTC_TS_RE.fullmatch(value):
            raise ValueError("event_ts_utc must match YYYY-MM-DDTHH:MM:SS.ffffffZ")
        return value

    @field_validator("persona", "role")
    @classmethod
    def _validate_token(cls, value: str) -> str:
        if not _SAFE_TOKEN_RE.fullmatch(value):
            raise ValueError("Field must contain only [A-Za-z0-9._-]")
        return value

    @field_validator("allowed_regions")
    @classmethod
    def _validate_regions(cls, value: str) -> str:
        if not _SAFE_REGIONS_RE.fullmatch(value):
            raise ValueError("allowed_regions must contain only [A-Za-z0-9_,]")
        return value

    @field_validator("prompt_hash")
    @classmethod
    def _validate_prompt_hash(cls, value: str) -> str:
        if not _HEX64_RE.fullmatch(value):
            raise ValueError("prompt_hash must be a lowercase 64-char SHA-256 hex digest")
        return value


class AuditReceipt(BaseModel):
    """Cryptographic receipt emitted after persisting an audit entry."""

    seq_id: int
    entry_id: UUID
    event_ts_utc: str
    prev_hash: str
    entry_hash: str
    persona: str
    allowed_regions: str
    status: str


class AuditVerificationResult(BaseModel):
    """Result of verifying the full audit.query_ledger HMAC hash chain."""

    valid: bool
    checked_rows: int
    head_hash: str
    broken_seq_id: int | None = None
    reason: str | None = None
