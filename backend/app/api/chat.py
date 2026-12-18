"""Native FastAPI SSE chat streaming endpoint (`POST /api/v1/chat/stream`).

Purpose:
    Streams typed SentinelBI reasoning milestones, FinOps SQL diffs, RLS-isolated data rows,
    Apache ECharts specs, executive narrative tokens, and cryptographic audit receipts over
    native `fastapi.sse` (`EventSourceResponse`, `ServerSentEvent`).

Responsibilities:
    - Validates request payload (`prompt`, `persona`, optional safe `thread_id`).
    - Resolves `UserContext` strictly server-side via `resolve_persona` (never trusting
      client-supplied `allowed_regions` or `pii_cleared` values).
    - Invokes the lifespan-compiled 7-node LangGraph `StateGraph` (`stream_mode=["custom",
      "updates"]`) and translates emitted events into wire-typed `ServerSentEvent` objects matching
      `frontend/src/types/sse.ts`.
    - Emits sanitized `error` + terminal `done` events if an unexpected failure occurs.

Dependencies:
    - `fastapi`, `fastapi.sse`, `pydantic`, `app.governance.personas`, and `app.agents.graph`.

Integration:
    Mounted in `app.main` and consumed by the React 19 `fetch()` + `eventsource-parser` client.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import AsyncIterable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agents.graph import PipelineDeps, _chunk_narrative, _record_audit_now
from app.agents.llm import (
    LlmProviderUnavailableError,
    LlmQuotaExceededError,
    LlmRateLimitError,
    is_quota_or_billing_error,
    is_rate_limit_error,
    is_transient_provider_error,
    reset_request_llm_attribution,
)
from app.governance.auth import resolve_chat_user
from app.governance.personas import UserContext, resolve_persona

logger = logging.getLogger("sentinelbi.api.chat")

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

_SAFE_THREAD_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class ChatStreamRequest(BaseModel):
    """Input payload for `POST /api/v1/chat/stream`."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=2000)
    persona: str = Field(default="APAC_Manager", min_length=1, max_length=64)
    thread_id: str | None = Field(default=None, max_length=128)

    @field_validator("prompt")
    @classmethod
    def _strip_prompt(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Prompt cannot be blank")
        return cleaned

    @field_validator("persona")
    @classmethod
    def _validate_persona(cls, value: str) -> str:
        # Validate server-side against PERSONA_REGISTRY before SSE headers are sent.
        return resolve_persona(value).persona

    @field_validator("thread_id")
    @classmethod
    def _validate_thread_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not _SAFE_THREAD_ID_RE.fullmatch(cleaned):
            raise ValueError("thread_id must match ^[A-Za-z0-9._-]{1,128}$")
        return cleaned


def _require_sentinel_graph(request: Request) -> Any:
    """Resolve the lifespan-compiled LangGraph pipeline before opening an SSE stream."""
    graph = getattr(request.app.state, "sentinel_graph", None)
    if graph is None:
        raise HTTPException(
            status_code=503,
            detail="SentinelBI agent pipeline is not initialized.",
        )
    return graph


def _authorize_chat_request(body: ChatStreamRequest, request: Request) -> UserContext:
    """Authenticate and authorize the requested persona BEFORE opening an SSE stream."""
    return resolve_chat_user(request, body.persona)


@router.post("/stream", response_class=EventSourceResponse)
async def stream_chat(
    body: ChatStreamRequest,
    request: Request,
    user: Annotated[UserContext, Depends(_authorize_chat_request)],
    graph: Annotated[Any, Depends(_require_sentinel_graph)],
) -> AsyncIterable[ServerSentEvent]:
    """Stream SentinelBI's 7-node governed NL2SQL & FinOps pipeline over native FastAPI SSE."""
    reset_request_llm_attribution()
    request_id = str(getattr(request.state, "request_id", str(uuid.uuid4())))
    raw_thread = body.thread_id or f"thread-{request_id}"
    # Namespace checkpoint thread_id by persona + region_hash to prevent cross-tenant state reuse.
    scoped_thread_id = f"{user.persona}:{user.region_hash}:{raw_thread}"
    cache_hit = False

    initial_state: dict[str, Any] = {
        "request_id": request_id,
        "prompt": body.prompt,
        "user": user,
        "cache_hit": False,
        "retry_count": 0,
        "last_error": None,
        "blocked_reason": None,
        "violation_code": None,
        "status": "ALLOWED",
        "audit_recorded": False,
        "audit_entry_id": None,
        "audit_hmac": None,
    }
    config: dict[str, Any] = {"configurable": {"thread_id": scoped_thread_id}}

    try:
        # Fast-path 4-Tag RBAC semantic cache hit: seals immutable CACHED audit receipt
        # BEFORE emitting data_rows while avoiding redundant LangGraph checkpoint round-trips.
        deps = getattr(request.app.state, "pipeline_deps", None)
        cache = deps.cache if isinstance(deps, PipelineDeps) else None
        if isinstance(deps, PipelineDeps) and cache is not None:
            cached = None
            try:
                cached = await cache.acheck(body.prompt, user)
            except Exception:
                logger.warning("RedisVL semantic cache lookup failed; falling back to graph")
                cached = None
            if cached is not None:
                yield ServerSentEvent(
                    event="stage_update",
                    data={
                        "stage": "intent_and_cache",
                        "status": "running",
                        "detail": f"Checking intent and 4-Tag RBAC cache for {user.persona}",
                    },
                )
                entry_id_str, entry_hmac = await _record_audit_now(
                    deps,
                    user=user,
                    prompt=body.prompt,
                    executed_sql=cached.optimized_sql,
                    status="CACHED",
                    row_count=cached.row_count,
                    subplans_removed=cached.subplans_removed,
                    request_id=request_id,
                    cache_hit=True,
                    retry_count=0,
                    violation_code=None,
                    masked_count=len(cached.masked_columns),
                )
                if entry_id_str is not None and entry_hmac is not None:
                    yield ServerSentEvent(
                        event="audit_receipt",
                        data={
                            "entry_id": entry_id_str,
                            "hmac_sha256": entry_hmac,
                            "persona": user.persona,
                            "allowed_regions": user.allowed_regions,
                        },
                    )
                yield ServerSentEvent(
                    event="stage_update",
                    data={
                        "stage": "intent_and_cache",
                        "status": "completed",
                        "detail": "4-Tag RBAC semantic cache hit",
                    },
                )
                yield ServerSentEvent(
                    event="sql_diff",
                    data={
                        "original_sql": cached.original_sql,
                        "optimized_sql": cached.optimized_sql,
                        "subplans_removed": cached.subplans_removed,
                        "estimated_cu_saved_pct": cached.estimated_cu_saved_pct,
                    },
                )
                yield ServerSentEvent(
                    event="data_rows",
                    data={
                        "columns": cached.columns,
                        "rows": cached.rows,
                        "row_count": cached.row_count,
                    },
                )
                if cached.chart_option:
                    yield ServerSentEvent(
                        event="chart_spec",
                        data={"title": cached.chart_title, "option": cached.chart_option},
                    )
                for text_chunk in _chunk_narrative(cached.narrative):
                    yield ServerSentEvent(event="token", data={"text": text_chunk})
                yield ServerSentEvent(
                    event="stage_update",
                    data={
                        "stage": "audit_and_cache",
                        "status": "completed",
                        "detail": "Audit ledger sealed",
                    },
                )
                yield ServerSentEvent(
                    event="done",
                    data={"request_id": request_id, "cache_hit": True},
                )
                return

        async for mode, chunk in graph.astream(
            initial_state,
            config=config,
            stream_mode=["custom", "updates"],
        ):
            if mode == "custom" and isinstance(chunk, dict):
                event_name = str(chunk.get("event") or "stage_update")
                payload = chunk.get("data")
                yield ServerSentEvent(event=event_name, data=payload)
            elif mode == "updates" and isinstance(chunk, dict):
                intent_out = chunk.get("intent_and_cache")
                if isinstance(intent_out, dict) and "cache_hit" in intent_out:
                    cache_hit = bool(intent_out["cache_hit"])
    except Exception as exc:
        if is_quota_or_billing_error(exc):
            logger.warning(
                "LLM provider credits/quota exhausted during chat SSE stream (request_id=%s)",
                request_id,
            )
            message = (
                str(exc)
                if isinstance(exc, LlmQuotaExceededError)
                else (
                    "All configured LLM providers are out of credits/quota. "
                    "Please top up API credits or verify fallback provider keys."
                )
            )
            yield ServerSentEvent(
                event="error",
                data={
                    "code": "LLM_QUOTA_EXCEEDED",
                    "message": message,
                    "request_id": request_id,
                },
            )
        elif is_rate_limit_error(exc):
            logger.warning(
                "LLM provider rate-limited during chat SSE stream (request_id=%s)", request_id
            )
            message = (
                str(exc)
                if isinstance(exc, LlmRateLimitError)
                else "Upstream LLM rate limit reached. Please retry shortly or switch LLM_PROVIDER."
            )
            yield ServerSentEvent(
                event="error",
                data={
                    "code": "LLM_RATE_LIMITED",
                    "message": message,
                    "request_id": request_id,
                },
            )
        elif is_transient_provider_error(exc):
            logger.warning(
                "LLM provider unreachable/unavailable during chat SSE stream (request_id=%s): %s",
                request_id,
                type(exc).__name__,
            )
            message = (
                str(exc)
                if isinstance(exc, LlmProviderUnavailableError)
                else (
                    "Upstream LLM provider is temporarily unreachable. "
                    "Please check network connectivity or retry shortly."
                )
            )
            yield ServerSentEvent(
                event="error",
                data={
                    "code": "LLM_PROVIDER_UNAVAILABLE",
                    "message": message,
                    "request_id": request_id,
                },
            )
        else:
            logger.exception("Unhandled error during chat SSE stream (request_id=%s)", request_id)
            yield ServerSentEvent(
                event="error",
                data={
                    "code": "STREAM_INTERNAL_ERROR",
                    "message": "An unexpected error occurred while executing the analytics stream.",
                    "request_id": request_id,
                },
            )

    yield ServerSentEvent(
        event="done",
        data={
            "request_id": request_id,
            "cache_hit": cache_hit,
        },
    )
