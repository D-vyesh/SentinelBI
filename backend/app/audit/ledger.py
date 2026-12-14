"""Tamper-evident HMAC-SHA256 audit ledger writer and chain integrity verifier.

Purpose:
    Appends immutable query audit entries to `audit.query_ledger` and verifies end-to-end
    cryptographic hash-chain continuity across all persisted rows.

Responsibilities:
    - Builds deterministic pipe-delimited canonical payloads binding SQL and sorted JSON
      metadata via SHA-256 digests.
    - Serializes concurrent chain writes using a PostgreSQL transaction-level advisory lock
      (`pg_advisory_xact_lock`) before reading the current head hash.
    - Verifies `prev_hash` linkage, Pydantic schema integrity, and constant-time HMAC-SHA256
      digests across every row in `verify_audit_chain`.

Dependencies:
    - `sqlalchemy.ext.asyncio.AsyncEngine` and `app.audit.schemas`.

Integration:
    Tested directly by `tests/unit/test_audit_ledger.py` and
    `tests/security/test_rls_and_audit_ledger.py`, and consumed by downstream governance and
    agent pipelines.
"""

from __future__ import annotations

import hashlib
import hmac
import json

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.audit.schemas import (
    GENESIS_HASH,
    AuditEntryCreate,
    AuditReceipt,
    AuditVerificationResult,
)

_AUDIT_CHAIN_LOCK_KEY = "sentinelbi_audit_chain"


def _canonical_json_dumps(metadata: dict[str, str | int | bool | None]) -> str:
    """Serialize metadata deterministically so hashing and JSONB persistence never drift."""
    return json.dumps(metadata, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _canonical_json_sha256(metadata: dict[str, str | int | bool | None]) -> str:
    return hashlib.sha256(_canonical_json_dumps(metadata).encode("utf-8")).hexdigest()


def build_canonical_string(prev_hash: str, entry: AuditEntryCreate) -> str:
    """Build deterministic pipe-delimited UTF-8 payload for keyed HMAC-SHA256 hashing.

    Fixed-format fields prohibit delimiter characters; arbitrary executed_sql and typed
    metadata are bound via unambiguous SHA-256 hex digests so delimiter ambiguity and
    JSONB formatting drift cannot occur.
    """
    sql_digest = hashlib.sha256(entry.executed_sql.encode("utf-8")).hexdigest()
    meta_digest = _canonical_json_sha256(entry.metadata)
    return "|".join(
        [
            prev_hash,
            str(entry.entry_id),
            entry.event_ts_utc,
            entry.persona,
            entry.role,
            entry.allowed_regions,
            "1" if entry.pii_cleared else "0",
            entry.prompt_hash,
            sql_digest,
            entry.status,
            str(entry.row_count),
            str(entry.subplans_removed),
            meta_digest,
        ]
    )


def compute_hmac(secret: str, payload: str) -> str:
    """Compute keyed HMAC-SHA256 hex digest over a canonical UTF-8 payload."""
    if not secret:
        raise ValueError("AUDIT_HMAC_SECRET must be a non-empty string")
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


async def append_audit_entry(
    engine: AsyncEngine,
    secret: str,
    entry: AuditEntryCreate,
) -> AuditReceipt:
    """Serialize chain extension via advisory lock and append an audit ledger row."""
    if not secret:
        raise ValueError("AUDIT_HMAC_SECRET must be configured before writing audit entries")

    async with engine.begin() as conn:
        # Serialize chain-head reads and inserts across concurrent transactions to prevent forks.
        await conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": _AUDIT_CHAIN_LOCK_KEY},
        )
        prev_hash = (
            await conn.scalar(
                text("SELECT entry_hash FROM audit.query_ledger ORDER BY seq_id DESC LIMIT 1")
            )
            or GENESIS_HASH
        )
        canonical = build_canonical_string(prev_hash, entry)
        entry_hash = compute_hmac(secret, canonical)

        seq_id = await conn.scalar(
            text(
                """
                INSERT INTO audit.query_ledger (
                    entry_id,
                    event_ts_utc,
                    persona,
                    role,
                    allowed_regions,
                    pii_cleared,
                    prompt_hash,
                    executed_sql,
                    status,
                    row_count,
                    subplans_removed,
                    prev_hash,
                    entry_hash,
                    metadata
                ) VALUES (
                    :entry_id,
                    :event_ts_utc,
                    :persona,
                    :role,
                    :allowed_regions,
                    :pii_cleared,
                    :prompt_hash,
                    :executed_sql,
                    :status,
                    :row_count,
                    :subplans_removed,
                    :prev_hash,
                    :entry_hash,
                    CAST(:metadata_json AS jsonb)
                )
                RETURNING seq_id
                """
            ),
            {
                "entry_id": entry.entry_id,
                "event_ts_utc": entry.event_ts_utc,
                "persona": entry.persona,
                "role": entry.role,
                "allowed_regions": entry.allowed_regions,
                "pii_cleared": entry.pii_cleared,
                "prompt_hash": entry.prompt_hash,
                "executed_sql": entry.executed_sql,
                "status": entry.status,
                "row_count": entry.row_count,
                "subplans_removed": entry.subplans_removed,
                "prev_hash": prev_hash,
                "entry_hash": entry_hash,
                "metadata_json": _canonical_json_dumps(entry.metadata),
            },
        )
        if seq_id is None:
            raise RuntimeError("Failed to retrieve seq_id from audit.query_ledger insert")

        return AuditReceipt(
            seq_id=int(seq_id),
            entry_id=entry.entry_id,
            event_ts_utc=entry.event_ts_utc,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
            persona=entry.persona,
            allowed_regions=entry.allowed_regions,
            status=entry.status,
        )


_VERIFY_SQL_BASE = """
SELECT
    seq_id,
    entry_id,
    event_ts_utc,
    persona,
    role,
    allowed_regions,
    pii_cleared,
    prompt_hash,
    executed_sql,
    status,
    row_count,
    subplans_removed,
    prev_hash,
    entry_hash,
    metadata
FROM {table}
ORDER BY seq_id ASC
"""

_VERIFY_QUERIES = {
    "audit.query_ledger": text(_VERIFY_SQL_BASE.format(table="audit.query_ledger")),
    "public.audit_ledger_verify_clone": text(
        _VERIFY_SQL_BASE.format(table="public.audit_ledger_verify_clone")
    ),
}


async def verify_audit_chain(
    engine: AsyncEngine,
    secret: str,
    *,
    table_name: str = "audit.query_ledger",
) -> AuditVerificationResult:
    """Verify hash-chain linkage and HMAC-SHA256 integrity across every ledger entry."""
    if not secret:
        raise ValueError("AUDIT_HMAC_SECRET must be configured before verifying audit chain")
    query = _VERIFY_QUERIES.get(table_name)
    if query is None:
        raise ValueError(f"Unsupported audit verification table: {table_name}")

    expected_prev = GENESIS_HASH
    checked = 0
    async with engine.connect() as conn:
        result = await conn.execute(query)
        for row in result.mappings():
            checked += 1
            seq_id = int(row["seq_id"])
            if row["prev_hash"] != expected_prev:
                return AuditVerificationResult(
                    valid=False,
                    checked_rows=checked,
                    head_hash=expected_prev,
                    broken_seq_id=seq_id,
                    reason="prev_hash chain linkage mismatch",
                )
            raw_meta = row["metadata"]
            parsed_meta = json.loads(raw_meta) if isinstance(raw_meta, str) else (raw_meta or {})
            try:
                reconstructed = AuditEntryCreate(
                    entry_id=row["entry_id"],
                    event_ts_utc=row["event_ts_utc"],
                    persona=row["persona"],
                    role=row["role"],
                    allowed_regions=row["allowed_regions"],
                    pii_cleared=bool(row["pii_cleared"]),
                    prompt_hash=row["prompt_hash"],
                    executed_sql=row["executed_sql"],
                    status=row["status"],
                    row_count=int(row["row_count"]),
                    subplans_removed=int(row["subplans_removed"]),
                    metadata=parsed_meta,
                )
            except ValidationError as exc:
                return AuditVerificationResult(
                    valid=False,
                    checked_rows=checked,
                    head_hash=expected_prev,
                    broken_seq_id=seq_id,
                    reason=f"Corrupted audit payload schema: {exc.errors()[0]['msg']}",
                )
            expected_hash = compute_hmac(
                secret,
                build_canonical_string(expected_prev, reconstructed),
            )
            # Constant-time comparison avoids timing leaks on HMAC signature validation.
            if not hmac.compare_digest(str(row["entry_hash"]), expected_hash):
                return AuditVerificationResult(
                    valid=False,
                    checked_rows=checked,
                    head_hash=expected_prev,
                    broken_seq_id=seq_id,
                    reason="HMAC-SHA256 verification failed for row payload",
                )
            expected_prev = str(row["entry_hash"])

    return AuditVerificationResult(
        valid=True,
        checked_rows=checked,
        head_hash=expected_prev,
    )
