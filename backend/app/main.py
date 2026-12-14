"""SentinelBI FastAPI application entrypoint.

Purpose:
    Initializes observability instrumentation and constructs the ASGI FastAPI application.

Responsibilities:
    - Configures Azure Monitor OpenTelemetry before importing FastAPI so ASGI middleware
      and HTTP instrumentation attach cleanly.
    - Sanitizes/assigns `x-request-id` correlation headers on every HTTP request/response.
    - Catches unhandled exceptions with sanitized 500 JSON responses (preventing secret or
      stack-trace leakage).
    - Exposes `/health` liveness checks and mounts domain API routers.

Dependencies:
    - `app.core.config.get_settings`, `app.api.semantic.router`, and optionally
      `azure.monitor.opentelemetry.configure_azure_monitor`.

Integration:
    Imported by `uvicorn app.main:app` and ASGI test clients (`tests/conftest.py`).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable

from app.core.config import get_settings

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

settings = get_settings()
if settings.applicationinsights_connection_string:
    from azure.monitor.opentelemetry import configure_azure_monitor

    configure_azure_monitor(
        connection_string=settings.applicationinsights_connection_string,
        logger_name="sentinelbi",
    )

import fastapi
from fastapi.responses import JSONResponse
from starlette.requests import Request
from starlette.responses import Response

from app.api.semantic import router as semantic_router


def create_app() -> fastapi.FastAPI:
    """Construct and configure the SentinelBI FastAPI application."""
    application = fastapi.FastAPI(
        title="SentinelBI API",
        version="0.1.0",
        description="Governed conversational BI and FinOps analytics platform.",
    )

    @application.middleware("http")
    async def attach_request_id(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        # Accept caller-provided request IDs only when they match safe log/header tokens;
        # otherwise mint a fresh UUID to prevent header injection or log forging.
        raw_id = (request.headers.get("x-request-id") or "").strip()
        request_id = raw_id if _SAFE_REQUEST_ID_RE.fullmatch(raw_id) else str(uuid.uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
        return response

    @application.exception_handler(Exception)
    async def safe_unhandled_exception_handler(
        request: Request,
        _exc: Exception,
    ) -> JSONResponse:
        # Never expose raw DB/internal exceptions or connection strings in 500 responses.
        request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
        return JSONResponse(
            status_code=500,
            content={
                "error": "internal_server_error",
                "message": "An unexpected error occurred. Reference x-request-id for diagnostics.",
                "request_id": request_id,
            },
            headers={"x-request-id": request_id},
        )

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        """Liveness check endpoint."""
        return {
            "status": "ok",
            "service": "sentinelbi",
            "environment": settings.environment,
        }

    application.include_router(semantic_router)

    return application


app = create_app()
