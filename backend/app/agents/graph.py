"""7-Node LangGraph Multi-Agent BI Pipeline with Bounded Self-Healing & Custom SSE Streaming.

Purpose:
    Orchestrates SentinelBI's end-to-end conversational analytics workflow inside a compiled
    LangGraph `StateGraph` backed by `AsyncPostgresSaver`, ensuring deterministic governance,
    FinOps optimization, PostgreSQL FORCE RLS execution, and HMAC-SHA256 audit logging wrap
    every LLM interaction.

Responsibilities:
    - Implements the 7 canonical graph nodes:
      1. `intent_and_cache` — intent classification + 4-Tag RBAC RedisVL `acheck()`.
      2. `schema_pruner` — PostgreSQL Hybrid RRF (`k=60`) top-8 schema & KPI retrieval.
      3. `nl2sql_compiler` — strict `json_schema` SQL compilation with self-healing feedback.
      4. `firewall_and_finops` — SQLGlot[c] allowlist/PII guard + SARGable/EXPLAIN optimizer.
      5. `rls_executor` — `sentinel_reader` execution inside verified `SET LOCAL` RLS tx with
         bounded max-2 self-healing retry loop back to `nl2sql_compiler`.
      6. `viz_and_narrative` — strict `ChartSpec` -> ECharts option + streamed narrative tokens.
      7. `audit_and_cache` — advisory-locked HMAC-SHA256 ledger append + 4-Tag cache `astore()`.
    - Emits typed custom events via `langgraph.config.get_stream_writer()` aligned verbatim
      with `frontend/src/types/sse.ts`.

Dependencies:
    - `langgraph`, `sqlalchemy`, `app.agents.{llm,schemas}`, `app.audit.{ledger,schemas}`,
      `app.cache.semantic_cache`, `app.db.session`, `app.finops.optimizer`,
      `app.governance.{personas,sql_firewall}`, and `app.semantic.retriever`.

Integration:
    Compiled with `AsyncPostgresSaver` in FastAPI lifespan (`app.main`) and streamed by
    `POST /api/v1/chat/stream` (`app.api.chat`).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, TypedDict
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy.exc import InterfaceError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agents.llm import BiLlmClient, get_request_llm_attribution
from app.agents.schemas import build_echarts_option
from app.audit.ledger import append_audit_entry
from app.audit.schemas import AuditEntryCreate
from app.cache.semantic_cache import CachedBiPayload, RbacSemanticCache
from app.core.config import Settings
from app.db.session import run_in_rls_transaction
from app.finops.optimizer import FinOpsOptimizer
from app.governance.personas import UserContext
from app.governance.sql_firewall import SqlFirewall
from app.semantic.retriever import HybridSemanticRetriever

logger = logging.getLogger("sentinelbi.agents.graph")

MAX_SELF_HEAL_RETRIES = 2
_EPHEMERAL_DEV_AUDIT_SECRET = secrets.token_hex(32)
_CREDENTIAL_URI_RE = re.compile(
    r"(?:postgresql(?:\+\w+)?|rediss?|https?)://[^\s'\"`]+",
    re.IGNORECASE,
)
_PASSWORD_KV_RE = re.compile(r"(?:password|pwd|secret|token)\s*=\s*\S+", re.IGNORECASE)


class AgentState(TypedDict, total=False):
    """Typed state flowing through the 7-node SentinelBI LangGraph pipeline."""

    request_id: str
    prompt: str
    user: UserContext
    intent: str
    cache_hit: bool
    semantic_context: str
    draft_sql: str
    draft_explanation: str
    validated_sql: str
    optimized_sql: str
    rewrites_applied: list[str]
    masked_columns: list[str]
    subplans_removed: int
    estimated_cu_saved_pct: float
    finops_summary: str
    columns: list[str]
    rows: list[dict[str, str | int | float | bool | None]]
    row_count: int
    chart_title: str
    chart_option: dict[str, Any]
    narrative: str
    retry_count: int
    last_error: str | None
    blocked_reason: str | None
    violation_code: str | None
    status: Literal["ALLOWED", "BLOCKED", "CACHED", "ERROR"]
    audit_recorded: bool
    audit_entry_id: str | None
    audit_hmac: str | None
    llm_provider: str | None
    llm_failover_from: str | None


@dataclass(slots=True)
class PipelineDeps:
    """Injected runtime dependencies bound to the compiled 7-node StateGraph."""

    settings: Settings
    app_engine: AsyncEngine | None
    reader_engine: AsyncEngine | None
    retriever: HybridSemanticRetriever | None
    firewall: SqlFirewall
    optimizer: FinOpsOptimizer
    cache: RbacSemanticCache | None
    llm: BiLlmClient


def _emit(event: str, data: dict[str, Any]) -> None:
    """Emit a typed custom SSE event payload through LangGraph's stream writer."""
    try:
        writer = get_stream_writer()
        writer({"event": event, "data": data})
    except Exception:
        # Outside a streaming graph invocation (e.g. direct node unit tests), safely no-op.
        return


def _serialize_cell(val: Any) -> str | int | float | bool | None:
    """Convert PostgreSQL scalar values into strict JSON-serializable primitives."""
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, UUID):
        return str(val)
    return str(val)


def _chunk_narrative(text_value: str, words_per_chunk: int = 8) -> list[str]:
    """Split narrative text into smooth word-boundary SSE token chunks."""
    words = text_value.split()
    if not words:
        return []
    chunks: list[str] = []
    for idx in range(0, len(words), words_per_chunk):
        piece = " ".join(words[idx : idx + words_per_chunk])
        chunks.append(piece if idx == 0 else f" {piece}")
    return chunks


def _sanitize_db_error(exc: Exception) -> str:
    """Strip connection URIs/credentials and return a concise, LLM-actionable PG diagnostic."""
    raw = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    scrubbed = _CREDENTIAL_URI_RE.sub("[REDACTED_URI]", raw)
    scrubbed = _PASSWORD_KV_RE.sub("[REDACTED_CREDENTIAL]", scrubbed)
    return scrubbed[:240]


def _resolve_audit_secret(settings: Settings) -> str:
    if settings.audit_hmac_secret:
        return settings.audit_hmac_secret
    if settings.environment == "development":
        logger.warning("AUDIT_HMAC_SECRET unset in development; using ephemeral per-process key")
        return _EPHEMERAL_DEV_AUDIT_SECRET
    raise ValueError("AUDIT_HMAC_SECRET must be configured outside development")


async def _record_audit_now(
    deps: PipelineDeps,
    *,
    user: UserContext,
    prompt: str,
    executed_sql: str,
    status: Literal["ALLOWED", "BLOCKED", "CACHED", "ERROR"],
    row_count: int,
    subplans_removed: int,
    request_id: str,
    cache_hit: bool,
    retry_count: int,
    violation_code: str | None,
    masked_count: int,
    llm_provider: str | None = None,
    llm_failover_from: str | None = None,
) -> tuple[str | None, str | None]:
    """Commit an immutable HMAC-SHA256 audit row shielded from mid-stream cancellation."""
    if deps.app_engine is None:
        return None, None
    secret = _resolve_audit_secret(deps.settings)
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    metadata: dict[str, str | int | bool | None] = {
        "request_id": request_id,
        "cache_hit": cache_hit,
        "retry_count": retry_count,
        "violation_code": violation_code,
        "masked_count": masked_count,
    }
    if llm_provider:
        metadata["llm_provider"] = llm_provider
    if llm_failover_from:
        metadata["llm_failover_from"] = llm_failover_from
    audit_entry = AuditEntryCreate(
        persona=user.persona,
        role=user.role,
        allowed_regions=user.allowed_regions,
        pii_cleared=user.pii_cleared,
        prompt_hash=prompt_hash,
        executed_sql=executed_sql,
        status=status,
        row_count=row_count,
        subplans_removed=subplans_removed,
        metadata=metadata,
    )
    receipt = await asyncio.shield(append_audit_entry(deps.app_engine, secret, audit_entry))
    entry_id_str = str(receipt.entry_id)
    entry_hmac = receipt.entry_hash
    _emit(
        "audit_receipt",
        {
            "entry_id": entry_id_str,
            "hmac_sha256": entry_hmac,
            "persona": receipt.persona,
            "allowed_regions": receipt.allowed_regions,
        },
    )
    return entry_id_str, entry_hmac


def build_sentinel_graph(
    deps: PipelineDeps,
    *,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Build and compile the 7-node SentinelBI `StateGraph`."""

    # Node 1: Intent Classification & 4-Tag RBAC Semantic Cache Check
    async def intent_and_cache(state: AgentState) -> dict[str, Any]:
        prompt = state["prompt"]
        user = state["user"]
        _emit(
            "stage_update",
            {
                "stage": "intent_and_cache",
                "status": "running",
                "detail": f"Checking intent and 4-Tag RBAC cache for {user.persona}",
            },
        )

        cached: CachedBiPayload | None = None
        if deps.cache is not None:
            try:
                cached = await deps.cache.acheck(prompt, user)
            except Exception:
                logger.warning("RedisVL semantic cache lookup failed; continuing with cache miss")
                cached = None

        if cached is not None:
            # Seal CACHED audit receipt BEFORE emitting data_rows so disconnect cannot evade audit.
            entry_id_str, entry_hmac = await _record_audit_now(
                deps,
                user=user,
                prompt=prompt,
                executed_sql=cached.optimized_sql,
                status="CACHED",
                row_count=cached.row_count,
                subplans_removed=cached.subplans_removed,
                request_id=state.get("request_id", ""),
                cache_hit=True,
                retry_count=0,
                violation_code=None,
                masked_count=len(cached.masked_columns),
            )
            _emit(
                "stage_update",
                {
                    "stage": "intent_and_cache",
                    "status": "completed",
                    "detail": "4-Tag RBAC semantic cache hit",
                },
            )
            _emit(
                "sql_diff",
                {
                    "original_sql": cached.original_sql,
                    "optimized_sql": cached.optimized_sql,
                    "subplans_removed": cached.subplans_removed,
                    "estimated_cu_saved_pct": cached.estimated_cu_saved_pct,
                },
            )
            _emit(
                "data_rows",
                {
                    "columns": cached.columns,
                    "rows": cached.rows,
                    "row_count": cached.row_count,
                },
            )
            if cached.chart_option:
                _emit(
                    "chart_spec",
                    {"title": cached.chart_title, "option": cached.chart_option},
                )
            for chunk in _chunk_narrative(cached.narrative):
                _emit("token", {"text": chunk})

            return {
                "intent": cached.intent,
                "cache_hit": True,
                "draft_sql": cached.original_sql,
                "validated_sql": cached.original_sql,
                "optimized_sql": cached.optimized_sql,
                "rewrites_applied": cached.rewrites_applied,
                "masked_columns": cached.masked_columns,
                "subplans_removed": cached.subplans_removed,
                "estimated_cu_saved_pct": cached.estimated_cu_saved_pct,
                "columns": cached.columns,
                "rows": cached.rows,
                "row_count": cached.row_count,
                "chart_title": cached.chart_title,
                "chart_option": cached.chart_option,
                "narrative": cached.narrative,
                "retry_count": 0,
                "last_error": None,
                "blocked_reason": None,
                "violation_code": None,
                "status": "CACHED",
                "audit_recorded": entry_id_str is not None,
                "audit_entry_id": entry_id_str,
                "audit_hmac": entry_hmac,
            }

        intent_res = await deps.llm.classify_intent(prompt, user)

        _emit(
            "stage_update",
            {
                "stage": "intent_and_cache",
                "status": "completed",
                "detail": f"Intent={intent_res.intent}; cache miss",
            },
        )
        # Explicitly reset all transient per-turn fields to prevent cross-turn state pollution.
        return {
            "intent": intent_res.intent,
            "cache_hit": False,
            "semantic_context": "",
            "draft_sql": "",
            "validated_sql": "",
            "optimized_sql": "",
            "rewrites_applied": [],
            "masked_columns": [],
            "subplans_removed": 0,
            "estimated_cu_saved_pct": 0.0,
            "finops_summary": "",
            "columns": [],
            "rows": [],
            "row_count": 0,
            "chart_title": "",
            "chart_option": {},
            "narrative": "",
            "retry_count": 0,
            "last_error": None,
            "blocked_reason": None,
            "violation_code": None,
            "status": "ALLOWED",
            "audit_recorded": False,
            "audit_entry_id": None,
            "audit_hmac": None,
            "llm_provider": None,
            "llm_failover_from": None,
        }

    # Node 2: Hybrid Semantic Schema & KPI Pruner (pgvector HNSW + dual tsvector RRF k=60)
    async def schema_pruner(state: AgentState) -> dict[str, Any]:
        prompt = state["prompt"]
        _emit(
            "stage_update",
            {
                "stage": "schema_pruner",
                "status": "running",
                "detail": "Retrieving top-8 semantic models, KPIs, and exemplars via Hybrid RRF",
            },
        )
        context_lines: list[str] = []
        hit_count = 0
        if deps.retriever is not None:
            try:
                search_res = await deps.retriever.retrieve(prompt, top_k=8)
                hit_count = len(search_res.hits)
                for hit in search_res.hits:
                    snippet = f"[{hit.object_type}] {hit.object_name}: {hit.description}"
                    if hit.ddl_context:
                        snippet += f" | SQL/DDL: {hit.ddl_context}"
                    context_lines.append(snippet)
            except Exception:
                logger.warning("HybridSemanticRetriever failed; continuing with fallback context")

        _emit(
            "stage_update",
            {
                "stage": "schema_pruner",
                "status": "completed",
                "detail": f"Pruned {hit_count} semantic context documents",
            },
        )
        return {"semantic_context": "\n".join(context_lines)}

    # Node 3: Strict JSON-Schema NL2SQL Compiler
    async def nl2sql_compiler(state: AgentState) -> dict[str, Any]:
        retry_count = int(state.get("retry_count", 0))
        detail = (
            f"Self-healing SQL compilation (retry {retry_count}/{MAX_SELF_HEAL_RETRIES})"
            if retry_count > 0
            else "Compiling governed PostgreSQL query via strict JSON schema"
        )
        _emit(
            "stage_update",
            {"stage": "nl2sql_compiler", "status": "running", "detail": detail},
        )
        draft = await deps.llm.generate_sql(
            state["prompt"],
            state.get("semantic_context", ""),
            state["user"],
            prior_error=state.get("last_error"),
            prior_sql=state.get("optimized_sql") or state.get("draft_sql"),
        )
        served_provider, failover_from = get_request_llm_attribution()
        resolved_provider = served_provider or state.get("llm_provider")
        resolved_failover_from = failover_from or state.get("llm_failover_from")
        stage_detail = draft.explanation[:160]
        if served_provider and failover_from:
            stage_detail = (
                f"{draft.explanation[:120]} [via {served_provider} — failover from {failover_from}]"
            )
        _emit(
            "stage_update",
            {
                "stage": "nl2sql_compiler",
                "status": "completed",
                "detail": stage_detail,
            },
        )
        return {
            "draft_sql": draft.sql,
            "draft_explanation": draft.explanation,
            "llm_provider": resolved_provider,
            "llm_failover_from": resolved_failover_from,
        }

    # Node 4: SQLGlot[c] Governance Firewall + FinOps SARGable Optimizer & EXPLAIN JSON
    async def firewall_and_finops(state: AgentState) -> dict[str, Any]:
        draft_sql = state.get("draft_sql", "")
        draft_explanation = state.get("draft_explanation", "")
        user = state["user"]
        request_id = state.get("request_id", "")

        _emit(
            "stage_update",
            {
                "stage": "firewall_and_finops",
                "status": "running",
                "detail": "Validating SQL AST, PII policy, and FinOps EXPLAIN cost plan",
            },
        )

        if not draft_sql.strip():
            lower_ctx = f"{state.get('prompt', '')} {draft_explanation}".lower()
            is_pii_refusal = (not user.pii_cleared) and any(
                kw in lower_ctx for kw in ("email", "phone", "full_name", "pii", "contact")
            )
            code = "PII_BLOCKED" if is_pii_refusal else "POLICY_REFUSAL"
            reason = (
                draft_explanation.strip()
                or "Query blocked by governance policy: restricted PII columns require clearance."
            )
            audit_sql_stub = f"-- BLOCKED ({code})"
            entry_id_str, entry_hmac = await _record_audit_now(
                deps,
                user=user,
                prompt=state["prompt"],
                executed_sql=audit_sql_stub,
                status="BLOCKED",
                row_count=0,
                subplans_removed=0,
                request_id=request_id,
                cache_hit=False,
                retry_count=int(state.get("retry_count", 0)),
                violation_code=code,
                masked_count=0,
                llm_provider=state.get("llm_provider"),
                llm_failover_from=state.get("llm_failover_from"),
            )
            _emit(
                "stage_update",
                {"stage": "firewall_and_finops", "status": "blocked", "detail": reason},
            )
            _emit(
                "error",
                {"code": code, "message": reason, "request_id": request_id},
            )
            return {
                "status": "BLOCKED",
                "blocked_reason": reason,
                "violation_code": code,
                "optimized_sql": audit_sql_stub,
                "validated_sql": "",
                "masked_columns": [],
                "subplans_removed": 0,
                "estimated_cu_saved_pct": 0.0,
                "audit_recorded": entry_id_str is not None,
                "audit_entry_id": entry_id_str,
                "audit_hmac": entry_hmac,
            }

        verdict = await asyncio.to_thread(deps.firewall.validate_and_rewrite, draft_sql, user)
        if not verdict.allowed or verdict.validated_sql is None:
            reason = verdict.blocked_reason or "Query rejected by SQL governance firewall."
            code = verdict.violation_code or "FIREWALL_BLOCKED"
            # Seal BLOCKED audit receipt BEFORE emitting SSE error frames (anti-evasion).
            entry_id_str, entry_hmac = await _record_audit_now(
                deps,
                user=user,
                prompt=state["prompt"],
                executed_sql=draft_sql,
                status="BLOCKED",
                row_count=0,
                subplans_removed=0,
                request_id=request_id,
                cache_hit=False,
                retry_count=int(state.get("retry_count", 0)),
                violation_code=code,
                masked_count=0,
                llm_provider=state.get("llm_provider"),
                llm_failover_from=state.get("llm_failover_from"),
            )
            _emit(
                "stage_update",
                {"stage": "firewall_and_finops", "status": "blocked", "detail": reason},
            )
            _emit(
                "error",
                {"code": code, "message": reason, "request_id": request_id},
            )
            return {
                "status": "BLOCKED",
                "blocked_reason": reason,
                "violation_code": code,
                "optimized_sql": draft_sql,
                "validated_sql": "",
                "masked_columns": [],
                "subplans_removed": 0,
                "estimated_cu_saved_pct": 0.0,
                "audit_recorded": entry_id_str is not None,
                "audit_entry_id": entry_id_str,
                "audit_hmac": entry_hmac,
            }

        try:
            finops = await deps.optimizer.optimize_and_explain(
                verdict.validated_sql,
                deps.reader_engine,
                user,
            )
        except SQLAlchemyError as exc:
            # If EXPLAIN fails on syntax/type error, keep rewritten SQL so rls_executor can
            # drive the bounded self-healing loop cleanly.
            logger.debug("Pre-execution EXPLAIN deferred to execution self-heal: %s", exc)
            opt_sql, rewrites = await asyncio.to_thread(
                deps.optimizer.rewrite_sql, verdict.validated_sql
            )
            if opt_sql != verdict.validated_sql:
                post_check = await asyncio.to_thread(
                    deps.firewall.validate_and_rewrite, opt_sql, user
                )
                if not post_check.allowed or post_check.validated_sql is None:
                    opt_sql = verdict.validated_sql
                    rewrites = []
                else:
                    opt_sql = post_check.validated_sql
            finops_summary = "Pre-execution EXPLAIN deferred."
            _emit(
                "stage_update",
                {
                    "stage": "firewall_and_finops",
                    "status": "completed",
                    "detail": "Firewall passed; EXPLAIN deferred to executor",
                },
            )
            return {
                "status": "ALLOWED",
                "validated_sql": verdict.validated_sql,
                "optimized_sql": opt_sql,
                "rewrites_applied": rewrites,
                "masked_columns": verdict.masked_columns,
                "subplans_removed": 0,
                "estimated_cu_saved_pct": 0.0,
                "finops_summary": finops_summary,
                "blocked_reason": None,
                "violation_code": None,
            }

        safe_optimized_sql = finops.optimized_sql
        applied_rewrites = finops.rewrites_applied
        if safe_optimized_sql != verdict.validated_sql:
            post_verdict = await asyncio.to_thread(
                deps.firewall.validate_and_rewrite, safe_optimized_sql, user
            )
            if not post_verdict.allowed or post_verdict.validated_sql is None:
                logger.warning(
                    "Post-rewrite firewall check rejected optimized SQL; reverting to validated SQL"
                )
                safe_optimized_sql = verdict.validated_sql
                applied_rewrites = []
            else:
                safe_optimized_sql = post_verdict.validated_sql

        finops_summary = (
            f"Pruned {finops.subplans_removed} partition(s); "
            f"estimated CU savings: {finops.estimated_cu_saved_pct:.1f}% "
            f"(${finops.estimated_usd_saved_per_1k_runs:.4f}/1k runs saved)."
        )
        _emit(
            "sql_diff",
            {
                "original_sql": finops.original_sql,
                "optimized_sql": safe_optimized_sql,
                "subplans_removed": finops.subplans_removed,
                "estimated_cu_saved_pct": finops.estimated_cu_saved_pct,
            },
        )
        _emit(
            "stage_update",
            {
                "stage": "firewall_and_finops",
                "status": "completed",
                "detail": finops_summary,
            },
        )
        return {
            "status": "ALLOWED",
            "validated_sql": verdict.validated_sql,
            "optimized_sql": safe_optimized_sql,
            "rewrites_applied": applied_rewrites,
            "masked_columns": verdict.masked_columns,
            "subplans_removed": finops.subplans_removed,
            "estimated_cu_saved_pct": finops.estimated_cu_saved_pct,
            "finops_summary": finops_summary,
            "blocked_reason": None,
            "violation_code": None,
        }

    # Node 5: Least-Privilege RLS Execution & Bounded Max-2 Self-Healing Retry
    async def rls_executor(state: AgentState) -> dict[str, Any]:
        sql = state["optimized_sql"]
        user = state["user"]
        retry_count = int(state.get("retry_count", 0))
        request_id = state.get("request_id", "")

        _emit(
            "stage_update",
            {
                "stage": "rls_executor",
                "status": "running",
                "detail": f"Executing query as sentinel_reader with RLS={user.allowed_regions}",
            },
        )

        if deps.reader_engine is None:
            _emit(
                "stage_update",
                {
                    "stage": "rls_executor",
                    "status": "completed",
                    "detail": "Reader engine unavailable; returned 0 rows",
                },
            )
            return {
                "columns": [],
                "rows": [],
                "row_count": 0,
                "last_error": None,
                "status": "ALLOWED",
            }

        try:

            async def _execute(
                conn: AsyncConnection,
            ) -> tuple[list[str], list[dict[str, str | int | float | bool | None]]]:
                result = await conn.exec_driver_sql(sql)
                cols = list(result.keys())
                raw_rows = result.mappings().all()
                serialized = [
                    {str(k): _serialize_cell(v) for k, v in row.items()} for row in raw_rows
                ]
                return cols, serialized

            columns, rows = await run_in_rls_transaction(
                deps.reader_engine,
                user.allowed_regions,
                _execute,
            )
        except (InterfaceError, ValueError) as exc:
            # Connection/interface or RLS context validation errors are not SQL self-healable.
            err_msg = _sanitize_db_error(exc)
            entry_id_str, entry_hmac = await _record_audit_now(
                deps,
                user=user,
                prompt=state["prompt"],
                executed_sql=sql,
                status="ERROR",
                row_count=0,
                subplans_removed=int(state.get("subplans_removed", 0)),
                request_id=request_id,
                cache_hit=False,
                retry_count=retry_count,
                violation_code="DB_EXECUTION_UNAVAILABLE",
                masked_count=len(state.get("masked_columns", [])),
                llm_provider=state.get("llm_provider"),
                llm_failover_from=state.get("llm_failover_from"),
            )
            _emit(
                "stage_update",
                {
                    "stage": "rls_executor",
                    "status": "blocked",
                    "detail": "Database connectivity or RLS context error",
                },
            )
            _emit(
                "error",
                {
                    "code": "DB_EXECUTION_UNAVAILABLE",
                    "message": "Database execution is temporarily unavailable.",
                    "request_id": request_id,
                },
            )
            return {
                "last_error": err_msg,
                "status": "ERROR",
                "columns": [],
                "rows": [],
                "row_count": 0,
                "audit_recorded": entry_id_str is not None,
                "audit_entry_id": entry_id_str,
                "audit_hmac": entry_hmac,
            }
        except SQLAlchemyError as exc:
            err_msg = _sanitize_db_error(exc)
            next_retry = retry_count + 1
            if next_retry <= MAX_SELF_HEAL_RETRIES:
                _emit(
                    "stage_update",
                    {
                        "stage": "rls_executor",
                        "status": "running",
                        "detail": (
                            f"Execution error; triggering self-healing retry "
                            f"{next_retry}/{MAX_SELF_HEAL_RETRIES}"
                        ),
                    },
                )
                return {
                    "retry_count": next_retry,
                    "last_error": err_msg,
                }

            entry_id_str, entry_hmac = await _record_audit_now(
                deps,
                user=user,
                prompt=state["prompt"],
                executed_sql=sql,
                status="ERROR",
                row_count=0,
                subplans_removed=int(state.get("subplans_removed", 0)),
                request_id=request_id,
                cache_hit=False,
                retry_count=next_retry,
                violation_code="SQL_EXECUTION_ERROR",
                masked_count=len(state.get("masked_columns", [])),
                llm_provider=state.get("llm_provider"),
                llm_failover_from=state.get("llm_failover_from"),
            )
            _emit(
                "stage_update",
                {
                    "stage": "rls_executor",
                    "status": "blocked",
                    "detail": "Query execution failed after maximum self-healing retries",
                },
            )
            _emit(
                "error",
                {
                    "code": "SQL_EXECUTION_ERROR",
                    "message": "Unable to execute analytical query after 2 self-healing attempts.",
                    "request_id": request_id,
                },
            )
            return {
                "retry_count": next_retry,
                "last_error": err_msg,
                "status": "ERROR",
                "columns": [],
                "rows": [],
                "row_count": 0,
                "audit_recorded": entry_id_str is not None,
                "audit_entry_id": entry_id_str,
                "audit_hmac": entry_hmac,
            }

        # Seal ALLOWED audit receipt BEFORE streaming data_rows so client disconnect cannot
        # exfiltrate rows without an immutable ledger record.
        entry_id_str, entry_hmac = await _record_audit_now(
            deps,
            user=user,
            prompt=state["prompt"],
            executed_sql=sql,
            status="ALLOWED",
            row_count=len(rows),
            subplans_removed=int(state.get("subplans_removed", 0)),
            request_id=request_id,
            cache_hit=False,
            retry_count=retry_count,
            violation_code=None,
            masked_count=len(state.get("masked_columns", [])),
            llm_provider=state.get("llm_provider"),
            llm_failover_from=state.get("llm_failover_from"),
        )

        _emit(
            "data_rows",
            {"columns": columns, "rows": rows, "row_count": len(rows)},
        )
        _emit(
            "stage_update",
            {
                "stage": "rls_executor",
                "status": "completed",
                "detail": f"Retrieved {len(rows)} RLS-isolated row(s)",
            },
        )
        return {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "last_error": None,
            "status": "ALLOWED",
            "audit_recorded": entry_id_str is not None,
            "audit_entry_id": entry_id_str,
            "audit_hmac": entry_hmac,
        }

    # Node 6: ChartSpec & Executive Narrative Synthesis
    async def viz_and_narrative(state: AgentState) -> dict[str, Any]:
        _emit(
            "stage_update",
            {
                "stage": "viz_and_narrative",
                "status": "running",
                "detail": "Synthesizing Apache ECharts specification and executive narrative",
            },
        )
        columns = state.get("columns", [])
        rows = state.get("rows", [])
        viz = await deps.llm.synthesize_viz_and_narrative(
            state["prompt"],
            state.get("optimized_sql", ""),
            columns,
            rows,
            state.get("finops_summary", ""),
        )
        served_provider, failover_from = get_request_llm_attribution()
        resolved_provider = served_provider or state.get("llm_provider")
        resolved_failover_from = failover_from or state.get("llm_failover_from")
        option = build_echarts_option(viz, columns, rows)
        _emit("chart_spec", {"title": viz.title, "option": option})
        for chunk in _chunk_narrative(viz.executive_narrative):
            _emit("token", {"text": chunk})

        viz_detail = f"Rendered {viz.chart_type} visualization"
        if served_provider and failover_from:
            viz_detail += f" [via {served_provider} — failover from {failover_from}]"
        _emit(
            "stage_update",
            {
                "stage": "viz_and_narrative",
                "status": "completed",
                "detail": viz_detail,
            },
        )
        return {
            "chart_title": viz.title,
            "chart_option": option,
            "narrative": viz.executive_narrative,
            "llm_provider": resolved_provider,
            "llm_failover_from": resolved_failover_from,
        }

    # Node 7: Cryptographic Audit Ledger Append (for BLOCKED/ERROR) & 4-Tag RBAC Cache Write
    async def audit_and_cache(state: AgentState) -> dict[str, Any]:
        user = state["user"]
        prompt = state["prompt"]
        status: Literal["ALLOWED", "BLOCKED", "CACHED", "ERROR"] = state.get("status", "ERROR")
        executed_sql = state.get("optimized_sql") or state.get("draft_sql") or ""
        row_count = int(state.get("row_count", 0))
        subplans_removed = int(state.get("subplans_removed", 0))

        _emit(
            "stage_update",
            {
                "stage": "audit_and_cache",
                "status": "running",
                "detail": f"Finalizing audit receipt and RBAC cache (status={status})",
            },
        )

        entry_id_str = state.get("audit_entry_id")
        entry_hmac = state.get("audit_hmac")

        if not state.get("audit_recorded", False):
            entry_id_str, entry_hmac = await _record_audit_now(
                deps,
                user=user,
                prompt=prompt,
                executed_sql=executed_sql,
                status=status,
                row_count=row_count,
                subplans_removed=subplans_removed,
                request_id=state.get("request_id", ""),
                cache_hit=bool(state.get("cache_hit", False)),
                retry_count=int(state.get("retry_count", 0)),
                violation_code=state.get("violation_code"),
                masked_count=len(state.get("masked_columns", [])),
                llm_provider=state.get("llm_provider"),
                llm_failover_from=state.get("llm_failover_from"),
            )

        # Populate 4-Tag RBAC semantic cache ONLY on fresh ALLOWED executions
        if status == "ALLOWED" and not state.get("cache_hit", False) and deps.cache is not None:
            try:
                payload = CachedBiPayload(
                    original_sql=state.get("validated_sql") or state.get("draft_sql") or "",
                    optimized_sql=executed_sql,
                    intent=state.get("intent", "analytics"),
                    subplans_removed=subplans_removed,
                    estimated_cu_saved_pct=float(state.get("estimated_cu_saved_pct", 0.0)),
                    rewrites_applied=list(state.get("rewrites_applied", [])),
                    masked_columns=list(state.get("masked_columns", [])),
                    columns=list(state.get("columns", [])),
                    rows=list(state.get("rows", [])),
                    row_count=row_count,
                    chart_title=state.get("chart_title", ""),
                    chart_option=dict(state.get("chart_option", {})),
                    narrative=state.get("narrative", ""),
                )
                await deps.cache.astore(prompt, payload, user)
            except Exception:
                logger.warning("Failed to populate RBAC semantic cache after ALLOWED query")

        _emit(
            "stage_update",
            {
                "stage": "audit_and_cache",
                "status": "completed",
                "detail": "Audit ledger sealed",
            },
        )
        return {
            "audit_recorded": entry_id_str is not None,
            "audit_entry_id": entry_id_str,
            "audit_hmac": entry_hmac,
        }

    # Conditional edge routers
    def _route_after_intent_cache(state: AgentState) -> str:
        if state.get("cache_hit"):
            return "audit_and_cache"
        return "schema_pruner"

    def _route_after_firewall(state: AgentState) -> str:
        if state.get("status") == "BLOCKED":
            return "audit_and_cache"
        return "rls_executor"

    def _route_after_rls_executor(state: AgentState) -> str:
        if state.get("last_error") and state.get("status") != "ERROR":
            return "nl2sql_compiler"
        if state.get("status") == "ERROR":
            return "audit_and_cache"
        return "viz_and_narrative"

    builder: StateGraph[AgentState] = StateGraph(AgentState)
    builder.add_node("intent_and_cache", intent_and_cache)
    builder.add_node("schema_pruner", schema_pruner)
    builder.add_node("nl2sql_compiler", nl2sql_compiler)
    builder.add_node("firewall_and_finops", firewall_and_finops)
    builder.add_node("rls_executor", rls_executor)
    builder.add_node("viz_and_narrative", viz_and_narrative)
    builder.add_node("audit_and_cache", audit_and_cache)

    builder.add_edge(START, "intent_and_cache")
    builder.add_conditional_edges(
        "intent_and_cache",
        _route_after_intent_cache,
        {"audit_and_cache": "audit_and_cache", "schema_pruner": "schema_pruner"},
    )
    builder.add_edge("schema_pruner", "nl2sql_compiler")
    builder.add_edge("nl2sql_compiler", "firewall_and_finops")
    builder.add_conditional_edges(
        "firewall_and_finops",
        _route_after_firewall,
        {"audit_and_cache": "audit_and_cache", "rls_executor": "rls_executor"},
    )
    builder.add_conditional_edges(
        "rls_executor",
        _route_after_rls_executor,
        {
            "nl2sql_compiler": "nl2sql_compiler",
            "audit_and_cache": "audit_and_cache",
            "viz_and_narrative": "viz_and_narrative",
        },
    )
    builder.add_edge("viz_and_narrative", "audit_and_cache")
    builder.add_edge("audit_and_cache", END)

    return builder.compile(checkpointer=checkpointer)
