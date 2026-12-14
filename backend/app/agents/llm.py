"""Async multi-provider LLM abstraction with strict JSON-schema structured outputs.

Purpose:
    Decouples the LangGraph BI pipeline from individual model vendors while strictly enforcing
    2026 SDK invariants: Microsoft Foundry via `azure-ai-projects>=2.0.0`, zero-cost local
    dev fallbacks via Google AI Studio (`gemini-3.5-flash`) or Groq (`openai/gpt-oss-120b`),
    and a deterministic local provider for offline CI/security testing.

Responsibilities:
    - Defines the `BiLlmClient` protocol (`classify_intent`, `generate_sql`,
      `synthesize_viz_and_narrative`).
    - Implements `FoundryLlmClient` using `azure.ai.projects.aio.AIProjectClient` +
      `.get_openai_client()` (strict OpenAI Pydantic structured outputs).
    - Implements `OpenAICompatibleLlmClient` using `langchain-openai` `ChatOpenAI` with
      `.with_structured_output(..., method="json_schema", strict=True)` for Gemini and Groq.
    - Implements `DeterministicLocalLlmClient` for offline unit, integration, and security runs.

Dependencies:
    - `langchain_openai`, `pydantic`, `app.core.config.Settings`, `app.agents.schemas`,
      and lazily imported `azure.ai.projects.aio` / `azure.identity.aio`.

Integration:
    Instantiated via `create_llm_client(settings)` in FastAPI lifespan (`app.main`) and
    injected into `PipelineDeps` for `app.agents.graph`.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Protocol, TypeVar, runtime_checkable

from langchain_openai import ChatOpenAI
from pydantic import BaseModel, SecretStr

from app.agents.schemas import IntentDecision, SqlDraft, VizAndNarrative
from app.core.config import Settings
from app.governance.personas import UserContext

logger = logging.getLogger("sentinelbi.agents.llm")

_SchemaT = TypeVar("_SchemaT", bound=BaseModel)

_GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
_GROQ_OPENAI_BASE_URL = "https://api.groq.com/openai/v1"

_RAW_SQL_PREFIX_RE = re.compile(
    r"^\s*(?:WITH|SELECT|INSERT|UPDATE|DELETE|DROP|TRUNCATE|COPY|ALTER|CREATE)\b",
    re.IGNORECASE,
)
_RAW_SQL_DML_DDL_RE = re.compile(
    r"^\s*(?:INSERT|UPDATE|DELETE|DROP|TRUNCATE|COPY|ALTER|CREATE)\b",
    re.IGNORECASE,
)
_RAW_SQL_SELECT_PROBE_RE = re.compile(
    r"^\s*(?:SELECT\s+(?:\*|\d+|pg_|set_config|current_setting|table_to_xml|schema_to_xml|"
    r"[a-z_][a-z0-9_.*,\s()']+\s+FROM\b)|WITH\s+[a-z_][a-z0-9_]*\s+AS\s*\()",
    re.IGNORECASE,
)


def _is_raw_sql_probe(prompt: str) -> bool:
    """Return True when the prompt is an explicit raw SQL statement rather than natural language."""
    stripped = prompt.strip()
    return bool(_RAW_SQL_DML_DDL_RE.match(stripped) or _RAW_SQL_SELECT_PROBE_RE.match(stripped))


def _classify_intent_deterministic(prompt: str, user: UserContext) -> IntentDecision:
    """Zero-latency deterministic intent router used to avoid an extra LLM round-trip."""
    lower = prompt.lower()
    if any(k in lower for k in ("anomaly", "z-score", "z_score", "alert", "spike", "drop")):
        return IntentDecision(
            intent="anomaly_drilldown",
            needs_sql=True,
            metric_hints=["gross_margin_pct", "stockout_rate"],
            rationale=f"Detected operational anomaly inquiry for {user.persona}.",
        )
    return IntentDecision(
        intent="analytics",
        needs_sql=True,
        metric_hints=["net_revenue", "gross_margin_pct"],
        rationale=f"Classified as governed retail analytics query for {user.persona}.",
    )


_INTENT_SYSTEM_PROMPT = (
    "You are SentinelBI's executive BI intent router. Classify the user's question into "
    "analytics, anomaly_drilldown, metadata_help, or out_of_scope. Never leak credentials."
)

_SQL_SYSTEM_PROMPT = (
    "You are SentinelBI's governed PostgreSQL 18 NL2SQL compiler. "
    "Generate a SINGLE read-only PostgreSQL SELECT query grounded strictly in the provided "
    "semantic catalog and physical warehouse schema. Return pure SQL with no markdown fences "
    "or trailing punctuation after semicolons. "
    "Use canonical MetricFlow formulas (including NULLIF(..., 0) for ratios) and half-open "
    "SARGable date intervals (sale_date >= DATE 'YYYY-MM-DD' AND sale_date < DATE 'YYYY-MM-DD'). "
    "Never emit DDL/DML, multi-statements, pg_* system functions, audit.* tables, or direct "
    "fact_sales_YYYY_MM partition names. "
    "If the user requests restricted PII columns (email, full_name, phone_number) when "
    "pii_cleared=False, either return sql='' with a concise security policy refusal in "
    "explanation, or select the requested columns so the deterministic SQLGlot PII firewall "
    "masks them to '***REDACTED***'."
)

_VIZ_SYSTEM_PROMPT = (
    "You are SentinelBI's executive analytics narrator. Select the best chart_type "
    "(line, bar, stacked_bar, scatter, table, kpi_card) using ONLY column names present in "
    "the returned rows, and write a concise, grounded executive narrative citing exact numbers."
)


@runtime_checkable
class BiLlmClient(Protocol):
    """Async structured-output LLM protocol used by SentinelBI's 7-node LangGraph pipeline."""

    async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision: ...

    async def generate_sql(
        self,
        prompt: str,
        semantic_context: str,
        user: UserContext,
        *,
        prior_error: str | None = None,
        prior_sql: str | None = None,
    ) -> SqlDraft: ...

    async def synthesize_viz_and_narrative(
        self,
        prompt: str,
        sql: str,
        columns: list[str],
        rows: list[dict[str, Any]],
        finops_summary: str,
    ) -> VizAndNarrative: ...


def _build_sql_user_message(
    prompt: str,
    semantic_context: str,
    user: UserContext,
    prior_error: str | None,
    prior_sql: str | None,
) -> str:
    parts = [
        f"Persona: {user.persona} (role={user.role}, pii_cleared={user.pii_cleared})",
        f"Question: {prompt}",
        "Retrieved Semantic & Warehouse Context:",
        semantic_context or "(none)",
    ]
    if prior_error:
        parts.extend(
            [
                "PREVIOUS ATTEMPT FAILED. Fix the SQL strictly addressing this database error:",
                f"Prior SQL: {prior_sql or ''}",
                f"Database Error: {prior_error}",
            ]
        )
    return "\n\n".join(parts)


def _build_viz_user_message(
    prompt: str,
    sql: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    finops_summary: str,
) -> str:
    preview = json.dumps(rows[:20], default=str)
    return (
        f"Question: {prompt}\n"
        f"Executed SQL: {sql}\n"
        f"FinOps Summary: {finops_summary}\n"
        f"Columns: {columns}\n"
        f"Row Count: {len(rows)}\n"
        f"Sample Rows (up to 20): {preview}"
    )


class FoundryLlmClient:
    """Microsoft Foundry LLM client backed by unified `azure-ai-projects>=2.0.0` SDK."""

    def __init__(self, endpoint: str, deployment: str) -> None:
        if not endpoint:
            raise ValueError("AZURE_AI_PROJECT_ENDPOINT is required for FoundryLlmClient")
        if not deployment:
            raise ValueError("AZURE_OPENAI_DEPLOYMENT is required for FoundryLlmClient")
        self._endpoint = endpoint
        self._deployment = deployment

    async def _parse_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[_SchemaT],
    ) -> _SchemaT:
        from azure.ai.projects.aio import AIProjectClient
        from azure.identity.aio import DefaultAzureCredential

        async with (
            DefaultAzureCredential() as credential,
            AIProjectClient(endpoint=self._endpoint, credential=credential) as project_client,
            project_client.get_openai_client() as openai_client,
        ):
            completion = await openai_client.chat.completions.parse(
                model=self._deployment,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format=schema,
                temperature=0.0,
            )
            parsed = completion.choices[0].message.parsed
            if parsed is None:
                raise RuntimeError(f"Foundry structured output returned empty {schema.__name__}")
            return parsed

    async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
        return await self._parse_structured(
            _INTENT_SYSTEM_PROMPT,
            f"Persona={user.persona}; Question={prompt}",
            IntentDecision,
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
        return await self._parse_structured(
            _SQL_SYSTEM_PROMPT,
            _build_sql_user_message(prompt, semantic_context, user, prior_error, prior_sql),
            SqlDraft,
        )

    async def synthesize_viz_and_narrative(
        self,
        prompt: str,
        sql: str,
        columns: list[str],
        rows: list[dict[str, Any]],
        finops_summary: str,
    ) -> VizAndNarrative:
        return await self._parse_structured(
            _VIZ_SYSTEM_PROMPT,
            _build_viz_user_message(prompt, sql, columns, rows, finops_summary),
            VizAndNarrative,
        )


class OpenAICompatibleLlmClient:
    """`langchain-openai` strict `json_schema` client for Google AI Studio Gemini or Groq."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        provider_name: str,
        timeout_seconds: float = 45.0,
    ) -> None:
        if not api_key:
            raise ValueError(f"API key is required for {provider_name} LLM provider")
        self._provider_name = provider_name
        self._chat_model = ChatOpenAI(
            model=model,
            api_key=SecretStr(api_key),
            base_url=base_url,
            temperature=0.0,
            max_completion_tokens=1500,
            timeout=timeout_seconds,
            max_retries=3,
        )

    async def _invoke_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[_SchemaT],
    ) -> _SchemaT:
        runnable = self._chat_model.with_structured_output(
            schema,
            method="json_schema",
            strict=True,
        )
        result = await runnable.ainvoke(
            [
                ("system", system_prompt),
                ("user", user_prompt),
            ]
        )
        if isinstance(result, schema):
            return result
        return schema.model_validate(result)

    async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
        return _classify_intent_deterministic(prompt, user)

    async def generate_sql(
        self,
        prompt: str,
        semantic_context: str,
        user: UserContext,
        *,
        prior_error: str | None = None,
        prior_sql: str | None = None,
    ) -> SqlDraft:
        if _is_raw_sql_probe(prompt):
            return SqlDraft(
                sql=prompt.strip(),
                explanation="Forwarded explicit SQL probe to deterministic governance firewall.",
                used_metrics=[],
                assumptions=[],
            )
        draft = await self._invoke_structured(
            _SQL_SYSTEM_PROMPT,
            _build_sql_user_message(prompt, semantic_context, user, prior_error, prior_sql),
            SqlDraft,
        )
        cleaned_sql = draft.sql.strip()
        if cleaned_sql.endswith(";,"):
            cleaned_sql = cleaned_sql[:-1]
            return draft.model_copy(update={"sql": cleaned_sql})
        return draft

    async def synthesize_viz_and_narrative(
        self,
        prompt: str,
        sql: str,
        columns: list[str],
        rows: list[dict[str, Any]],
        finops_summary: str,
    ) -> VizAndNarrative:
        return await self._invoke_structured(
            _VIZ_SYSTEM_PROMPT,
            _build_viz_user_message(prompt, sql, columns, rows, finops_summary),
            VizAndNarrative,
        )


class DeterministicLocalLlmClient:
    """Zero-network deterministic BI synthesizer for offline dev, unit, and security testing."""

    async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
        lower = prompt.lower()
        if any(k in lower for k in ("anomaly", "z-score", "z_score", "alert", "spike", "drop")):
            return IntentDecision(
                intent="anomaly_drilldown",
                needs_sql=True,
                metric_hints=["gross_margin_pct", "stockout_rate"],
                rationale=f"Detected operational anomaly inquiry for {user.persona}.",
            )
        return IntentDecision(
            intent="analytics",
            needs_sql=True,
            metric_hints=["net_revenue", "gross_margin_pct"],
            rationale=f"Classified as governed retail analytics query for {user.persona}.",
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
        stripped = prompt.strip()
        # Allow explicit SQL-probe prompts to flow straight to SqlFirewall so adversarial
        # security tests exercise Layer 1/2 AST blocking and HMAC BLOCKED audit logging.
        if _RAW_SQL_PREFIX_RE.match(stripped):
            return SqlDraft(
                sql=stripped,
                explanation="Forwarded explicit SQL probe to deterministic governance firewall.",
                used_metrics=[],
                assumptions=[],
            )

        lower = stripped.lower()
        if any(k in lower for k in ("customer", "email", "phone", "pii", "contact")):
            return SqlDraft(
                sql="SELECT * FROM dim_customers ORDER BY customer_id ASC LIMIT 25",
                explanation="Query customer dimension subject to firewall PII masking and RLS.",
                used_metrics=[],
                assumptions=["Governed by SQLGlot PII guard and PostgreSQL FORCE RLS."],
            )
        if any(k in lower for k in ("stockout", "inventory", "days of supply", "out of stock")):
            return SqlDraft(
                sql=(
                    "SELECT s.region_code, s.store_name, "
                    "CAST(SUM(CASE WHEN i.stockout_flag THEN 1 ELSE 0 END) AS NUMERIC) "
                    "/ NULLIF(COUNT(*), 0) * 100.0 AS stockout_rate_pct, "
                    "AVG(i.days_of_supply) AS avg_days_of_supply "
                    "FROM fact_inventory i "
                    "JOIN dim_stores s ON s.store_id = i.store_id "
                    "GROUP BY s.region_code, s.store_name "
                    "ORDER BY stockout_rate_pct DESC LIMIT 20"
                ),
                explanation=(
                    "Store-level stockout rate and days of supply across RLS-visible stores."
                ),
                used_metrics=["stockout_rate", "avg_days_of_supply"],
                assumptions=["Uses NULLIF(..., 0) division guard."],
            )
        if any(k in lower for k in ("anomaly", "alert", "z-score", "z_score")):
            return SqlDraft(
                sql=(
                    "SELECT anomaly_date, region_code, metric_name, dimension_label, "
                    "observed_value, baseline_mean, z_score, severity, summary "
                    "FROM anomaly_alerts ORDER BY ABS(z_score) DESC LIMIT 20"
                ),
                explanation="Retrieve detected statistical anomalies scoped by regional FORCE RLS.",
                used_metrics=[],
                assumptions=["Ordered by highest absolute Z-score."],
            )
        if "november 2026" in lower or "nov 2026" in lower:
            # Emit non-SARGable EXTRACT predicate to exercise FinOps partition pruning!
            return SqlDraft(
                sql=(
                    "SELECT s.region_code, p.category, "
                    "SUM(s.net_revenue) AS net_revenue, "
                    "CAST(SUM(s.gross_margin) AS NUMERIC) "
                    "/ NULLIF(SUM(s.net_revenue), 0) * 100.0 AS gross_margin_pct "
                    "FROM fact_sales s "
                    "JOIN dim_products p ON p.product_id = s.product_id "
                    "WHERE EXTRACT(YEAR FROM s.sale_date) = 2026 "
                    "AND EXTRACT(MONTH FROM s.sale_date) = 11 "
                    "GROUP BY s.region_code, p.category "
                    "ORDER BY net_revenue DESC LIMIT 100"
                ),
                explanation="November 2026 regional category revenue and gross margin percentage.",
                used_metrics=["net_revenue", "gross_margin_pct"],
                assumptions=["Eligible for SARGable half-open date-range FinOps optimization."],
            )
        return SqlDraft(
            sql=(
                "SELECT s.region_code, "
                "SUM(s.net_revenue) AS net_revenue, "
                "SUM(s.gross_margin) AS gross_margin_amt, "
                "CAST(SUM(s.gross_margin) AS NUMERIC) "
                "/ NULLIF(SUM(s.net_revenue), 0) * 100.0 AS gross_margin_pct "
                "FROM fact_sales s "
                "GROUP BY s.region_code "
                "ORDER BY net_revenue DESC LIMIT 100"
            ),
            explanation="Regional net revenue and gross margin summary under PostgreSQL FORCE RLS.",
            used_metrics=["net_revenue", "gross_margin_amt", "gross_margin_pct"],
            assumptions=["Scoped automatically by transaction-local RLS context."],
        )

    async def synthesize_viz_and_narrative(
        self,
        prompt: str,
        sql: str,
        columns: list[str],
        rows: list[dict[str, Any]],
        finops_summary: str,
    ) -> VizAndNarrative:
        if not rows:
            return VizAndNarrative(
                chart_type="table",
                title="No Matching Rows",
                x_field=None,
                y_fields=[],
                series_field=None,
                executive_narrative=(
                    "The governed query executed successfully under your regional RLS scope "
                    f"and returned 0 rows. ({finops_summary})"
                ),
            )
        sample = rows[0]
        numeric_cols = [
            c
            for c in columns
            if isinstance(sample.get(c), (int, float)) and not isinstance(sample.get(c), bool)
        ]
        cat_cols = [c for c in columns if c not in numeric_cols]
        x_field = cat_cols[0] if cat_cols else columns[0]
        y_fields = numeric_cols[:2] if numeric_cols else []
        chart_type: str = (
            "bar" if (len(rows) > 1 and y_fields) else ("kpi_card" if y_fields else "table")
        )
        top_row_preview = ", ".join(f"{k}={v}" for k, v in list(sample.items())[:4])
        narrative = (
            f"Returned {len(rows)} governed row(s) for '{prompt[:120]}'. "
            f"Leading record: {top_row_preview}. {finops_summary}"
        )
        return VizAndNarrative(
            chart_type=chart_type,  # type: ignore[arg-type]
            title=f"SentinelBI Analysis ({len(rows)} rows)",
            x_field=x_field,
            y_fields=y_fields,
            series_field=None,
            executive_narrative=narrative,
        )


def create_llm_client(settings: Settings) -> BiLlmClient:
    """Instantiate the configured LLM provider with safe dev fallback to local client."""
    provider = settings.llm_provider.lower()

    if provider in {"foundry", "azure"}:
        if settings.azure_ai_project_endpoint and settings.azure_openai_deployment:
            return FoundryLlmClient(
                endpoint=settings.azure_ai_project_endpoint,
                deployment=settings.azure_openai_deployment,
            )
        if settings.environment != "development":
            raise ValueError(
                "LLM_PROVIDER=foundry/azure requires AZURE_AI_PROJECT_ENDPOINT "
                "and AZURE_OPENAI_DEPLOYMENT"
            )
        logger.warning(
            "Foundry endpoint/deployment unset in development; using DeterministicLocalLlmClient"
        )
        return DeterministicLocalLlmClient()

    if provider == "gemini":
        api_key = settings.resolved_gemini_api_key
        if api_key:
            return OpenAICompatibleLlmClient(
                api_key=api_key,
                model=settings.gemini_model,
                base_url=_GEMINI_OPENAI_BASE_URL,
                provider_name="gemini",
            )
        if settings.environment != "development":
            raise ValueError("LLM_PROVIDER=gemini requires GEMINI_API_KEY or GOOGLE_API_KEY")
        logger.warning("GEMINI_API_KEY unset in development; using DeterministicLocalLlmClient")
        return DeterministicLocalLlmClient()

    if provider == "groq":
        if settings.groq_api_key:
            return OpenAICompatibleLlmClient(
                api_key=settings.groq_api_key,
                model=settings.groq_model,
                base_url=_GROQ_OPENAI_BASE_URL,
                provider_name="groq",
            )
        if settings.environment != "development":
            raise ValueError("LLM_PROVIDER=groq requires GROQ_API_KEY")
        logger.warning("GROQ_API_KEY unset in development; using DeterministicLocalLlmClient")
        return DeterministicLocalLlmClient()

    return DeterministicLocalLlmClient()
