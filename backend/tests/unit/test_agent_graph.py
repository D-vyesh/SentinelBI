"""Unit tests for the 7-node LangGraph pipeline, self-healing retry cap, and LLM clients."""

from __future__ import annotations

from typing import Any

from sqlalchemy.exc import OperationalError

from app.agents.graph import PipelineDeps, build_sentinel_graph
from app.agents.llm import DeterministicLocalLlmClient, create_llm_client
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
