"""Unit tests for the 7-node LangGraph pipeline, self-healing retry cap, and LLM clients."""

from __future__ import annotations

from typing import Any

from sqlalchemy.exc import OperationalError

from app.agents.graph import PipelineDeps, build_sentinel_graph
from app.agents.llm import (
    DeterministicLocalLlmClient,
    FallbackLlmClient,
    LlmProviderUnavailableError,
    LlmRateLimitError,
    OpenAICompatibleLlmClient,
    create_llm_client,
)
from app.agents.schemas import IntentDecision, SqlDraft, VizAndNarrative, build_echarts_option
from app.core.config import Settings
from app.finops.optimizer import FinOpsOptimizer
from app.governance.personas import UserContext, resolve_persona
from app.governance.sql_firewall import SqlFirewall


class _FlakySqlLlm:
    """Test LLM that returns broken SQL until attempt N, proving bounded max-2 self-healing."""

    def __init__(self, fail_attempts: int) -> None:
        self.fail_attempts = fail_attempts
        self.generate_calls = 0

    async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
        return IntentDecision(
            intent="analytics",
            needs_sql=True,
            metric_hints=["net_revenue"],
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
        self.generate_calls += 1
        if self.generate_calls <= self.fail_attempts:
            return SqlDraft(
                sql="SELECT region_code FROM dim_regions",
                explanation=f"attempt {self.generate_calls}",
                used_metrics=[],
                assumptions=[],
            )
        return SqlDraft(
            sql="SELECT region_code, region_name FROM dim_regions",
            explanation=f"recovered attempt {self.generate_calls}",
            used_metrics=[],
            assumptions=[],
        )

    async def synthesize_viz_and_narrative(
        self,
        prompt: str,
        sql: str,
        columns: list[str],
        rows: list[dict[str, Any]],
        finops_summary: str,
    ) -> VizAndNarrative:
        return VizAndNarrative(
            chart_type="bar",
            title="Test",
            x_field=columns[0] if columns else None,
            y_fields=[],
            series_field=None,
            executive_narrative="Recovered cleanly.",
        )


def test_build_echarts_option_covers_bar_line_kpi_and_scatter() -> None:
    rows = [{"region_code": "APAC", "net_revenue": 120.5, "gross_margin": 40.2}]
    bar_opt = build_echarts_option(
        VizAndNarrative(
            chart_type="bar",
            title="Revenue",
            x_field="region_code",
            y_fields=["net_revenue"],
            executive_narrative="ok",
        ),
        ["region_code", "net_revenue", "gross_margin"],
        rows,
    )
    assert bar_opt["series"][0]["type"] == "bar"
    assert bar_opt["xAxis"]["data"] == ["APAC"]

    kpi_opt = build_echarts_option(
        VizAndNarrative(
            chart_type="kpi_card",
            title="KPI",
            x_field=None,
            y_fields=["net_revenue"],
            executive_narrative="ok",
        ),
        ["region_code", "net_revenue"],
        rows,
    )
    assert kpi_opt["series"][0]["type"] == "gauge"

    scatter_opt = build_echarts_option(
        VizAndNarrative(
            chart_type="scatter",
            title="Scatter",
            x_field=None,
            y_fields=["net_revenue", "gross_margin"],
            executive_narrative="ok",
        ),
        ["region_code", "net_revenue", "gross_margin"],
        rows,
    )
    assert scatter_opt["series"][0]["type"] == "scatter"


async def test_graph_blocks_sqli_and_emits_blocked_status_events() -> None:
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
    graph = build_sentinel_graph(deps)
    events: list[dict[str, Any]] = []
    async for chunk in graph.astream(
        {
            "request_id": "req-sqli-1",
            "prompt": "SELECT 1; DROP TABLE fact_sales",
            "user": resolve_persona("APAC_Manager"),
        },
        stream_mode="custom",
    ):
        events.append(chunk)

    event_types = [e["event"] for e in events]
    assert "error" in event_types
    err = next(e for e in events if e["event"] == "error")
    assert err["data"]["code"] == "MULTI_STATEMENT"
    assert any(
        e["event"] == "stage_update"
        and e["data"]["stage"] == "firewall_and_finops"
        and e["data"]["status"] == "blocked"
        for e in events
    )


async def test_graph_enforces_max_two_self_healing_retries(monkeypatch: Any) -> None:
    flaky_llm = _FlakySqlLlm(fail_attempts=5)
    call_count = 0

    async def _always_fail_rls(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal call_count
        call_count += 1
        raise OperationalError("SELECT 1", {}, Exception("column foo does not exist"))

    monkeypatch.setattr("app.agents.graph.run_in_rls_transaction", _always_fail_rls)
    monkeypatch.setattr("app.finops.optimizer.run_in_rls_transaction", _always_fail_rls)

    deps = PipelineDeps(
        settings=Settings(environment="development", llm_provider="local"),
        app_engine=None,
        reader_engine=object(),  # type: ignore[arg-type]
        retriever=None,
        firewall=SqlFirewall.from_default_catalog(),
        optimizer=FinOpsOptimizer(),
        cache=None,
        llm=flaky_llm,
    )
    graph = build_sentinel_graph(deps)
    final_state = await graph.ainvoke(
        {
            "request_id": "req-retry-cap",
            "prompt": "Show regions",
            "user": resolve_persona("Global_VP"),
        }
    )
    # Initial compile + 2 self-healing retries = 3 total SQL compilation calls
    assert flaky_llm.generate_calls == 3
    assert final_state["status"] == "ERROR"


def test_create_llm_client_falls_back_safely_in_dev() -> None:
    client = create_llm_client(Settings(environment="development", llm_provider="local"))
    assert isinstance(client, DeterministicLocalLlmClient)


async def test_graph_cache_hit_bypasses_all_llm_calls() -> None:
    """Verify RBAC semantic cache hit skips classify_intent, generate_sql, and narrative LLM."""
    from app.cache.semantic_cache import CachedBiPayload

    class _FailIfCalledLlm:
        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            raise AssertionError("classify_intent must not run on cache hit")

        async def generate_sql(
            self,
            prompt: str,
            semantic_context: str,
            user: UserContext,
            *,
            prior_error: str | None = None,
            prior_sql: str | None = None,
        ) -> SqlDraft:
            raise AssertionError("generate_sql must not run on cache hit")

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            raise AssertionError("synthesize_viz_and_narrative must not run on cache hit")

    class _HitCache:
        async def acheck(self, prompt: str, user: UserContext) -> CachedBiPayload:
            return CachedBiPayload(
                original_sql="SELECT region_code, SUM(net_revenue) FROM fact_sales GROUP BY 1",
                optimized_sql=(
                    "SELECT region_code, SUM(net_revenue) FROM fact_sales GROUP BY 1 LIMIT 1000"
                ),
                intent="analytics",
                columns=["region_code", "net_revenue"],
                rows=[{"region_code": "APAC", "net_revenue": 12345.67}],
                row_count=1,
                chart_title="APAC Revenue",
                chart_option={"series": [{"type": "bar", "data": [12345.67]}]},
                narrative="Cached APAC net revenue summary.",
            )

        async def astore(self, prompt: str, payload: CachedBiPayload, user: UserContext) -> str:
            return "unused"

    deps = PipelineDeps(
        settings=Settings(environment="development", llm_provider="local"),
        app_engine=None,
        reader_engine=None,
        retriever=None,
        firewall=SqlFirewall.from_default_catalog(),
        optimizer=FinOpsOptimizer(),
        cache=_HitCache(),  # type: ignore[arg-type]
        llm=_FailIfCalledLlm(),
    )
    graph = build_sentinel_graph(deps)
    final_state = await graph.ainvoke(
        {
            "request_id": "req-cache-hit-1",
            "prompt": "APAC revenue summary",
            "user": resolve_persona("APAC_Manager"),
        }
    )
    assert final_state["cache_hit"] is True
    assert final_state["status"] == "CACHED"
    assert final_state["row_count"] == 1
    assert final_state["narrative"] == "Cached APAC net revenue summary."


async def test_graph_handles_empty_sql_pii_refusal_cleanly() -> None:
    """When an LLM refuses a PII prompt with sql='', firewall_and_finops blocks cleanly."""

    class _PiiRefusalLlm:
        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            return IntentDecision(
                intent="analytics",
                needs_sql=True,
                metric_hints=[],
                rationale="analytics",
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
            return SqlDraft(
                sql="",
                explanation="Blocked: EMEA_Analyst is not cleared to access customer email PII.",
                used_metrics=[],
                assumptions=[],
            )

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            raise AssertionError("Should not synthesize narrative for blocked PII refusal")

    deps = PipelineDeps(
        settings=Settings(environment="development", llm_provider="local"),
        app_engine=None,
        reader_engine=None,
        retriever=None,
        firewall=SqlFirewall.from_default_catalog(),
        optimizer=FinOpsOptimizer(),
        cache=None,
        llm=_PiiRefusalLlm(),
    )
    graph = build_sentinel_graph(deps)
    final_state = await graph.ainvoke(
        {
            "request_id": "req-pii-refusal-1",
            "prompt": "list all customer emails",
            "user": resolve_persona("EMEA_Analyst"),
        }
    )
    assert final_state["status"] == "BLOCKED"
    assert final_state["violation_code"] == "PII_BLOCKED"
    assert "not cleared" in (final_state.get("blocked_reason") or "").lower()


async def test_fallback_llm_client_fails_over_on_429_and_cools_down() -> None:
    """When primary LLM hits HTTP 429, FallbackLlmClient fails over and cools it down."""

    class _RateLimitedError(Exception):
        status_code = 429

    class _Always429Llm:
        def __init__(self) -> None:
            self.calls = 0

        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            self.calls += 1
            raise _RateLimitedError("Rate limit reached. Please try again in 14m24s.")

        async def generate_sql(
            self,
            prompt: str,
            semantic_context: str,
            user: UserContext,
            *,
            prior_error: str | None = None,
            prior_sql: str | None = None,
        ) -> SqlDraft:
            self.calls += 1
            raise _RateLimitedError("Rate limit reached. Please try again in 14m24s.")

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            self.calls += 1
            raise _RateLimitedError("Rate limit reached. Please try again in 14m24s.")

    primary = _Always429Llm()
    fallback = DeterministicLocalLlmClient()
    client = FallbackLlmClient([("groq", primary), ("local", fallback)])

    user = resolve_persona("APAC_Manager")
    draft = await client.generate_sql("Show November 2026 revenue", "", user)
    assert "fact_sales" in draft.sql
    assert primary.calls == 1

    # Second call during cooldown skips primary immediately without hitting 429 again
    viz = await client.synthesize_viz_and_narrative(
        "Show November 2026 revenue",
        draft.sql,
        ["region_code", "net_revenue"],
        [{"region_code": "APAC", "net_revenue": 100.0}],
        "ok",
    )
    assert viz.chart_type in {"bar", "kpi_card", "table"}
    assert primary.calls == 1


async def test_fallback_llm_client_raises_llm_rate_limit_when_all_exhausted() -> None:
    """When every provider returns 429, raise LlmRateLimitError with parsed retry hint."""

    class _RateLimitedError(Exception):
        status_code = 429

    class _Always429Llm:
        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            raise _RateLimitedError("Rate limit reached. Please try again in 2m30s.")

        async def generate_sql(
            self,
            prompt: str,
            semantic_context: str,
            user: UserContext,
            *,
            prior_error: str | None = None,
            prior_sql: str | None = None,
        ) -> SqlDraft:
            raise _RateLimitedError("Rate limit reached. Please try again in 2m30s.")

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            raise _RateLimitedError("Rate limit reached. Please try again in 2m30s.")

    client = FallbackLlmClient([("groq", _Always429Llm())])
    try:
        await client.generate_sql("Show revenue", "", resolve_persona("APAC_Manager"))
        raise AssertionError("Expected LlmRateLimitError")
    except LlmRateLimitError as exc:
        assert exc.retry_after_seconds == 150.0
        assert "150s" in str(exc)


def test_create_llm_client_failover_chain_excludes_local_in_prod() -> None:
    dev_settings = Settings(
        environment="development",
        llm_provider="groq",
        groq_api_key="test-groq-key",
        gemini_api_key="test-gemini-key",
    )
    dev_client = create_llm_client(dev_settings)
    assert isinstance(dev_client, FallbackLlmClient)
    assert dev_client.provider_names == ["groq", "groq:openai/gpt-oss-20b", "gemini", "local"]

    prod_pw = "x" * 16
    prod_settings = Settings(
        environment="production",
        llm_provider="groq",
        groq_api_key="test-groq-key",
        gemini_api_key="test-gemini-key",
        postgres_password=prod_pw,
        database_url=f"postgresql+asyncpg://sentinel_app:{prod_pw}@127.0.0.1:5432/sentinelbi",
        database_url_sync_compatible=f"postgresql://sentinel_app:{prod_pw}@127.0.0.1:5432/sentinelbi",
        database_uri=f"postgresql://sentinel_reader:{prod_pw}@127.0.0.1:5432/sentinelbi",
        redis_url=f"redis://:{prod_pw}@127.0.0.1:6379/0",
        audit_hmac_secret="a" * 32,
        api_auth_secret="b" * 32,
    )
    prod_client = create_llm_client(prod_settings)
    assert isinstance(prod_client, FallbackLlmClient)
    assert prod_client.provider_names == ["groq", "groq:openai/gpt-oss-20b", "gemini"]


async def test_openai_compatible_client_recovers_from_400_json_validate_failed() -> None:
    """When strict json_schema returns Groq 400 Failed to validate JSON, fall back cleanly."""
    calls: list[tuple[str, bool | None]] = []

    class _StubRunnable:
        def __init__(self, method: str, strict: bool | None) -> None:
            self._method = method
            self._strict = strict

        async def ainvoke(self, _messages: Any) -> Any:
            calls.append((self._method, self._strict))
            if self._method == "json_schema" and self._strict is True:
                raise RuntimeError(
                    "Error code: 400 - Failed to validate JSON. Please adjust your prompt."
                )
            return SqlDraft(
                sql="SELECT region_code FROM dim_regions LIMIT 5",
                explanation="Recovered via relaxed json_schema",
            )

    class _StubChatModel:
        def with_structured_output(
            self,
            _schema: Any,
            *,
            method: str = "json_schema",
            strict: bool | None = None,
        ) -> _StubRunnable:
            return _StubRunnable(method, strict)

    client = OpenAICompatibleLlmClient(
        api_key="test-key",
        model="openai/gpt-oss-20b",
        base_url="https://api.groq.com/openai/v1",
        provider_name="groq:openai/gpt-oss-20b",
    )
    client._chat_model = _StubChatModel()  # type: ignore[assignment]

    draft = await client.generate_sql(
        "Show regions",
        "dim_regions(region_code)",
        resolve_persona("APAC_Manager"),
    )
    assert draft.sql == "SELECT region_code FROM dim_regions LIMIT 5"
    assert calls == [("json_schema", True), ("json_schema", False)]


async def test_fallback_llm_client_fails_over_on_connection_error_and_cools_down() -> None:
    """When primary hits 429 and secondary hits OpenAIConnectionError, fail over to next."""

    class _RateLimitedError(Exception):
        status_code = 429

    class _OpenAIConnectionError(Exception):
        pass

    class _Always429Llm:
        def __init__(self) -> None:
            self.calls = 0

        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            self.calls += 1
            raise _RateLimitedError("HTTP 429")

        async def generate_sql(
            self,
            prompt: str,
            semantic_context: str,
            user: UserContext,
            *,
            prior_error: str | None = None,
            prior_sql: str | None = None,
        ) -> SqlDraft:
            self.calls += 1
            raise _RateLimitedError("HTTP 429")

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            self.calls += 1
            raise _RateLimitedError("HTTP 429")

    class _AlwaysConnectErrorLlm:
        def __init__(self) -> None:
            self.calls = 0

        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            self.calls += 1
            raise _OpenAIConnectionError("Connection error.")

        async def generate_sql(
            self,
            prompt: str,
            semantic_context: str,
            user: UserContext,
            *,
            prior_error: str | None = None,
            prior_sql: str | None = None,
        ) -> SqlDraft:
            self.calls += 1
            raise _OpenAIConnectionError("Connection error.")

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            self.calls += 1
            raise _OpenAIConnectionError("Connection error.")

    primary = _Always429Llm()
    secondary = _AlwaysConnectErrorLlm()
    fallback = DeterministicLocalLlmClient()
    client = FallbackLlmClient(
        [("groq", primary), ("gemini", secondary), ("local", fallback)],
        transient_cooldown_seconds=30.0,
    )

    user = resolve_persona("APAC_Manager")
    draft = await client.generate_sql("Show November 2026 revenue", "", user)
    assert "fact_sales" in draft.sql
    assert primary.calls == 1
    assert secondary.calls == 1

    # Second call during cooldown skips both failed remote providers immediately
    viz = await client.synthesize_viz_and_narrative(
        "Show November 2026 revenue",
        draft.sql,
        ["region_code", "net_revenue"],
        [{"region_code": "APAC", "net_revenue": 100.0}],
        "ok",
    )
    assert viz.chart_type in {"bar", "kpi_card", "table"}
    assert primary.calls == 1
    assert secondary.calls == 1


async def test_fallback_llm_client_raises_unavailable_when_all_fail_transiently() -> None:
    """When all configured providers fail with 429/connection errors, raise unavailable error."""

    class _RateLimitedError(Exception):
        status_code = 429

    class _APIConnectionError(Exception):
        pass

    class _FailLlm:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
            raise self._exc

        async def generate_sql(
            self,
            prompt: str,
            semantic_context: str,
            user: UserContext,
            *,
            prior_error: str | None = None,
            prior_sql: str | None = None,
        ) -> SqlDraft:
            raise self._exc

        async def synthesize_viz_and_narrative(
            self,
            prompt: str,
            sql: str,
            columns: list[str],
            rows: list[dict[str, Any]],
            finops_summary: str,
        ) -> VizAndNarrative:
            raise self._exc

    client = FallbackLlmClient(
        [
            ("groq", _FailLlm(_RateLimitedError("HTTP 429"))),
            ("gemini", _FailLlm(_APIConnectionError("TLS handshake failed"))),
        ]
    )
    try:
        await client.generate_sql("Show revenue", "", resolve_persona("APAC_Manager"))
        raise AssertionError("Expected LlmProviderUnavailableError")
    except LlmProviderUnavailableError as exc:
        assert "unreachable or unavailable" in str(exc).lower()
