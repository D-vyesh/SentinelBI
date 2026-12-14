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
    except Exception:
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
