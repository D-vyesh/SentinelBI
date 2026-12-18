"""Unit tests for Phase 3 FastAPI routes (SSE chat, audit ledger/verify, lakehouse, OTel order)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from httpx import ASGITransport, AsyncClient

from app.agents.graph import PipelineDeps, build_sentinel_graph
from app.agents.llm import (
    DeterministicLocalLlmClient,
    LlmProviderUnavailableError,
    LlmQuotaExceededError,
    LlmRateLimitError,
)
from app.agents.schemas import IntentDecision, SqlDraft, VizAndNarrative
from app.core.config import Settings
from app.finops.optimizer import FinOpsOptimizer
from app.governance.personas import UserContext
from app.governance.sql_firewall import SqlFirewall
from app.main import create_app


def _parse_sse_wire(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse standard text/event-stream blocks into `(event, json_data)` tuples."""
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_body.replace("\r\n", "\n").split("\n\n"):
        if not block.strip() or block.lstrip().startswith(":"):
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_azure_monitor_configured_before_fastapi_import() -> None:
    """Verify configure_azure_monitor(logger_name='sentinelbi') precedes `import fastapi`."""
    main_src = (Path(__file__).resolve().parents[2] / "app" / "main.py").read_text(encoding="utf-8")
    otel_pos = main_src.index('logger_name="sentinelbi"')
    fastapi_pos = main_src.index("import fastapi")
    assert otel_pos < fastapi_pos


async def test_chat_stream_rejects_unknown_persona_and_streams_native_sse() -> None:
    """Verify POST /api/v1/chat/stream validates persona server-side and emits native SSE events."""
    test_app = create_app()
    deps = PipelineDeps(
        settings=Settings(environment="development", llm_provider="local"),
        app_engine=None,
        reader_engine=None,
        retriever=None,
        firewall=SqlFirewall.from_default_catalog(),
        optimizer=FinOpsOptimizer(),
        cache=None,
        llm=DeterministicLocalLlmClient(),
    )
    test_app.state.sentinel_graph = build_sentinel_graph(deps)

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        bad_resp = await client.post(
            "/api/v1/chat/stream",
            json={"prompt": "Show revenue", "persona": "SuperAdmin_Fake"},
        )
        assert bad_resp.status_code == 422

        # Extra client-supplied RBAC fields MUST be rejected (`extra="forbid"`)
        escalate_resp = await client.post(
            "/api/v1/chat/stream",
            json={
                "prompt": "Show revenue",
                "persona": "APAC_Manager",
                "allowed_regions": "APAC,EMEA,NA,LATAM",
                "pii_cleared": True,
            },
        )
        assert escalate_resp.status_code == 422

        ok_resp = await client.post(
            "/api/v1/chat/stream",
            json={"prompt": "Show November 2026 revenue by region", "persona": "APAC_Manager"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.headers["content-type"].startswith("text/event-stream")

        events = _parse_sse_wire(ok_resp.text)
        event_names = [name for name, _ in events]
        assert "stage_update" in event_names
        assert "sql_diff" in event_names
        assert "chart_spec" in event_names
        assert "token" in event_names
        assert event_names[-1] == "done"
        assert events[-1][1]["cache_hit"] is False


async def test_lakehouse_snapshots_endpoint_returns_parity() -> None:
    """Verify GET /api/v1/lakehouse/snapshots returns Iceberg snapshots and DuckDB parity."""
    test_app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get("/api/v1/lakehouse/snapshots")
        assert resp.status_code == 200
        data = resp.json()
        assert data["table"] == "retail.fact_sales"
        assert data["snapshot_count"] >= 1
        assert data["duckdb_row_count"] == 500_050
        assert len(data["snapshots"]) == data["snapshot_count"]


async def test_chat_stream_emits_clean_rate_limit_sse_error() -> None:
    """Verify upstream 429 rate-limit errors emit LLM_RATE_LIMITED instead of generic 500 error."""

    class _ExhaustedLlm:
        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            return IntentDecision(
                intent="analytics",
                needs_sql=True,
                metric_hints=[],
                rationale="test",
            )

        async def generate_sql(
            self,
            prompt: str,
            semantic_context: str,
            user: UserContext,
            *,
            prior_error: str | None = None,
            prior_sql: str | None = None,
        ) -> SqlDraft:
            raise LlmRateLimitError(
                "All configured LLM providers are currently rate-limited. Please retry in ~60s.",
                retry_after_seconds=60.0,
            )

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            raise AssertionError("Should not reach narrative synthesis")

    test_app = create_app()
    deps = PipelineDeps(
        settings=Settings(environment="development", llm_provider="local"),
        app_engine=None,
        reader_engine=None,
        retriever=None,
        firewall=SqlFirewall.from_default_catalog(),
        optimizer=FinOpsOptimizer(),
        cache=None,
        llm=_ExhaustedLlm(),
    )
    test_app.state.sentinel_graph = build_sentinel_graph(deps)

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.post(
            "/api/v1/chat/stream",
            json={"prompt": "Show APAC revenue", "persona": "APAC_Manager"},
        )
        assert resp.status_code == 200
        events = _parse_sse_wire(resp.text)
        err_events = [data for name, data in events if name == "error"]
        assert len(err_events) == 1
        assert err_events[0]["code"] == "LLM_RATE_LIMITED"
        assert "rate-limited" in err_events[0]["message"].lower()
        assert events[-1][0] == "done"


async def test_chat_stream_surfaces_llm_provider_unavailable_error_cleanly() -> None:
    """When all LLM providers are unreachable, emit LLM_PROVIDER_UNAVAILABLE SSE error."""

    class _UnreachableLlm:
        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            return IntentDecision(
                intent="analytics",
                needs_sql=True,
                metric_hints=[],
                rationale="test",
            )

        async def generate_sql(
            self,
            prompt: str,
            semantic_context: str,
            user: UserContext,
            *,
            prior_error: str | None = None,
            prior_sql: str | None = None,
        ) -> SqlDraft:
            raise LlmProviderUnavailableError(
                "All configured LLM providers are currently unreachable or unavailable."
            )

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            raise AssertionError("Should not reach narrative synthesis")

    test_app = create_app()
    deps = PipelineDeps(
        settings=Settings(environment="development", llm_provider="local"),
        app_engine=None,
        reader_engine=None,
        retriever=None,
        firewall=SqlFirewall.from_default_catalog(),
        optimizer=FinOpsOptimizer(),
        cache=None,
        llm=_UnreachableLlm(),
    )
    test_app.state.sentinel_graph = build_sentinel_graph(deps)

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.post(
            "/api/v1/chat/stream",
            json={"prompt": "Show APAC revenue", "persona": "APAC_Manager"},
        )
        assert resp.status_code == 200
        events = _parse_sse_wire(resp.text)
        err_events = [data for name, data in events if name == "error"]
        assert len(err_events) == 1
        assert err_events[0]["code"] == "LLM_PROVIDER_UNAVAILABLE"
        assert "unreachable" in err_events[0]["message"].lower()
        assert events[-1][0] == "done"


async def test_chat_stream_surfaces_llm_quota_exceeded_error_cleanly() -> None:
    """When all LLM providers are out of credits/quota, emit LLM_QUOTA_EXCEEDED SSE error."""

    class _OutOfCreditsLlm:
        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            return IntentDecision(
                intent="analytics",
                needs_sql=True,
                metric_hints=[],
                rationale="test",
            )

        async def generate_sql(
            self,
            prompt: str,
            semantic_context: str,
            user: UserContext,
            *,
            prior_error: str | None = None,
            prior_sql: str | None = None,
        ) -> SqlDraft:
            raise LlmQuotaExceededError(
                "All configured LLM providers are out of credits/quota or unauthorized."
            )

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            raise AssertionError("Should not reach narrative synthesis")

    test_app = create_app()
    deps = PipelineDeps(
        settings=Settings(environment="development", llm_provider="local"),
        app_engine=None,
        reader_engine=None,
        retriever=None,
        firewall=SqlFirewall.from_default_catalog(),
        optimizer=FinOpsOptimizer(),
        cache=None,
        llm=_OutOfCreditsLlm(),
    )
    test_app.state.sentinel_graph = build_sentinel_graph(deps)

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.post(
            "/api/v1/chat/stream",
            json={"prompt": "Show APAC revenue", "persona": "APAC_Manager"},
        )
        assert resp.status_code == 200
        events = _parse_sse_wire(resp.text)
        err_events = [data for name, data in events if name == "error"]
        assert len(err_events) == 1
        assert err_events[0]["code"] == "LLM_QUOTA_EXCEEDED"
        assert "credits/quota" in err_events[0]["message"].lower()
        assert events[-1][0] == "done"
