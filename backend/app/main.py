"""SentinelBI FastAPI application entrypoint.

Azure Monitor OpenTelemetry MUST be configured prior to importing FastAPI so
ASGI middleware and HTTP instrumentation attach cleanly.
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

    return application


app = create_app()
