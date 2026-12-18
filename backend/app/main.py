"""SentinelBI FastAPI application entrypoint.

Purpose:
    Initializes observability instrumentation, manages async database/cache/checkpointer
    lifespan resources, and constructs the ASGI FastAPI application.

Responsibilities:
    - Configures Azure Monitor OpenTelemetry (`logger_name="sentinelbi"`) strictly BEFORE
      importing FastAPI so ASGI middleware and HTTP instrumentation attach cleanly.
    - Manages FastAPI `lifespan` for `app_engine` (`sentinel_app`), `reader_engine`
      (`sentinel_reader`), LangGraph `AsyncPostgresSaver`, 4-Tag RBAC RedisVL
      `RbacSemanticCache`, `HybridSemanticRetriever`, `SqlFirewall`, `FinOpsOptimizer`,
      and the compiled 7-node LangGraph `StateGraph`.
    - Sanitizes/assigns `x-request-id` correlation headers on every HTTP request/response.
    - Catches unhandled exceptions with sanitized 500 JSON responses (preventing secret or
      stack-trace leakage).
    - Exposes `/health` liveness checks and mounts domain API routers (`/api/v1/chat/stream`,
      `/api/v1/audit/ledger`, `/api/v1/audit/verify`, `/api/v1/lakehouse/snapshots`,
      `/api/v1/semantic/*`, `/api/v1/anomalies`, `/api/v1/anomalies/scan`).

Dependencies:
    - `app.core.config.get_settings`, `app.api.*`, `app.agents.*`, `app.cache.*`,
      `app.db.session`, `app.finops.optimizer`, `app.governance.sql_firewall`,
      `app.semantic.*`, `langgraph.checkpoint.postgres.aio.AsyncPostgresSaver`, and
      optionally `azure.monitor.opentelemetry.configure_azure_monitor`.

Integration:
    Imported by `uvicorn app.main:app` and ASGI test clients (`tests/conftest.py`).
"""

from __future__ import annotations

import asyncio
import logging
import re
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from app.core.config import get_settings

if sys.platform == "win32":
    # psycopg 3 async (LangGraph AsyncPostgresSaver) requires SelectorEventLoop on Windows.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

settings = get_settings()
if settings.applicationinsights_connection_string:
    from azure.monitor.opentelemetry import configure_azure_monitor

    configure_azure_monitor(
        connection_string=settings.applicationinsights_connection_string,
        logger_name="sentinelbi",
    )

import fastapi
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from starlette.requests import Request
from starlette.responses import Response

from app.agents.graph import PipelineDeps, build_sentinel_graph
from app.agents.llm import create_llm_client, get_llm_client_status
from app.api.anomalies import router as anomalies_router
from app.api.audit import router as audit_router
from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.lakehouse import router as lakehouse_router
from app.api.semantic import router as semantic_router
from app.cache.semantic_cache import RbacSemanticCache
from app.db.session import create_app_engine, create_reader_engine
from app.finops.optimizer import FinOpsOptimizer
from app.governance.sql_firewall import SqlFirewall
from app.semantic.embeddings import create_embedding_provider
from app.semantic.retriever import HybridSemanticRetriever

logger = logging.getLogger("sentinelbi.main")


@asynccontextmanager
async def _app_lifespan(application: fastapi.FastAPI) -> AsyncIterator[None]:
    """Initialize and tear down DB pools, AsyncPostgresSaver, RedisVL cache, and LangGraph."""
    runtime_settings = get_settings()
    app_engine = create_app_engine(runtime_settings)
    reader_engine = create_reader_engine(runtime_settings)
    embedding_provider = create_embedding_provider(runtime_settings)
    firewall = SqlFirewall.from_default_catalog(
        default_limit=runtime_settings.sql_firewall_default_limit,
        pii_mode=runtime_settings.sql_firewall_pii_mode,
    )
    optimizer = FinOpsOptimizer()
    llm_client = create_llm_client(runtime_settings)
    retriever = HybridSemanticRetriever(reader_engine, embedding_provider)

    effective_schema_version = (
        f"{runtime_settings.semantic_schema_version}_{runtime_settings.sql_firewall_pii_mode}"
    )
    cache: RbacSemanticCache | None = None
    if runtime_settings.redis_url.strip():
        try:
            cache = await RbacSemanticCache.create(
                redis_url=runtime_settings.redis_url,
                embedding_provider=embedding_provider,
                distance_threshold=runtime_settings.semantic_cache_distance_threshold,
                ttl_seconds=runtime_settings.semantic_cache_ttl_seconds,
                schema_version=effective_schema_version,
            )
        except Exception:
            logger.warning(
                "RedisVL semantic cache unavailable during startup; "
                "continuing without semantic cache"
            )
            cache = None
    else:
        logger.info("REDIS_URL is empty; running without RedisVL semantic cache")

    async with AsyncExitStack() as exit_stack:
        checkpointer: AsyncPostgresSaver | None = None
        try:
            checkpoint_pool: AsyncConnectionPool[
                AsyncConnection[DictRow]
            ] = await exit_stack.enter_async_context(
                AsyncConnectionPool(
                    conninfo=runtime_settings.resolved_langgraph_conn_string,
                    min_size=2,
                    max_size=12,
                    open=False,
                    connection_class=AsyncConnection[DictRow],
                    kwargs={
                        "autocommit": True,
                        "prepare_threshold": 0,
                        "row_factory": dict_row,
                    },
                )
            )
            await checkpoint_pool.open(wait=True)
            checkpointer = AsyncPostgresSaver(
                checkpoint_pool,
                serde=JsonPlusSerializer(
                    allowed_msgpack_modules=[("app.governance.personas", "UserContext")]
                ),
            )
            await checkpointer.setup()
        except Exception:
            logger.warning(
                "AsyncPostgresSaver unavailable during startup; compiling graph without PG saver"
            )
            checkpointer = None

        deps = PipelineDeps(
            settings=runtime_settings,
            app_engine=app_engine,
            reader_engine=reader_engine,
            retriever=retriever,
            firewall=firewall,
            optimizer=optimizer,
            cache=cache,
            llm=llm_client,
        )
        sentinel_graph = build_sentinel_graph(deps, checkpointer=checkpointer)

        application.state.app_engine = app_engine
        application.state.reader_engine = reader_engine
        application.state.semantic_cache = cache
        application.state.pipeline_deps = deps
        application.state.sentinel_graph = sentinel_graph
        application.state.checkpointer = checkpointer

        # Pre-warm static CertyFAST report and DB pools per worker to eliminate cold-start spikes.
        try:
            from sqlalchemy import text as sa_text

            from app.api.semantic import prewarm_static_governance_report

            await prewarm_static_governance_report(runtime_settings.semantic_dir)
            async with app_engine.connect() as conn:
                await conn.execute(sa_text("SELECT 1"))
            async with reader_engine.connect() as conn:
                await conn.execute(sa_text("SELECT 1"))
        except Exception:
            logger.debug("Optional lifespan pre-warm skipped (DB unavailable)")

        try:
            yield
        finally:
            if cache is not None:
                await cache.aclose()
            await reader_engine.dispose()
            await app_engine.dispose()


def create_app() -> fastapi.FastAPI:
    """Construct and configure the SentinelBI FastAPI application."""
    runtime_settings = get_settings()
    is_dev = runtime_settings.environment == "development"
    application = fastapi.FastAPI(
        title="SentinelBI API",
        version="0.1.0",
        description="Governed conversational BI and FinOps analytics platform.",
        docs_url="/docs" if is_dev else None,
        redoc_url="/redoc" if is_dev else None,
        openapi_url="/openapi.json" if is_dev else None,
        lifespan=_app_lifespan,
    )

    cors_origins = runtime_settings.resolved_cors_origins
    if cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Accept",
                "X-Sentinel-Persona",
                "X-Request-Id",
            ],
            expose_headers=["x-request-id"],
            max_age=600,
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
        response.headers.setdefault("x-content-type-options", "nosniff")
        response.headers.setdefault("cache-control", "no-store")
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
    async def health() -> dict[str, Any]:
        """Liveness check endpoint with non-sensitive active LLM failover visibility."""
        current_settings = get_settings()
        payload: dict[str, Any] = {
            "status": "ok",
            "service": "sentinelbi",
            "environment": current_settings.environment,
        }
        deps = getattr(application.state, "pipeline_deps", None)
        if deps is not None and getattr(deps, "llm", None) is not None:
            llm_status = get_llm_client_status(deps.llm)
            payload["llm_provider"] = llm_status["active_provider"]
            payload["llm_failover_active"] = bool(llm_status["failover_active"])
            payload["llm_chain"] = llm_status["providers"]
        else:
            payload["llm_provider"] = current_settings.llm_provider
            payload["llm_failover_active"] = False
        return payload

    application.include_router(auth_router)
    application.include_router(chat_router)
    application.include_router(audit_router)
    application.include_router(lakehouse_router)
    application.include_router(semantic_router)
    application.include_router(anomalies_router)

    return application


app = create_app()
