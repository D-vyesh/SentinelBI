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
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any, Protocol, TypeVar, runtime_checkable

from langchain_openai import ChatOpenAI
from pydantic import BaseModel, SecretStr, ValidationError

from app.agents.schemas import IntentDecision, SqlDraft, VizAndNarrative
from app.core.config import Settings
from app.governance.personas import UserContext

logger = logging.getLogger("sentinelbi.agents.llm")

_SchemaT = TypeVar("_SchemaT", bound=BaseModel)
_ResultT = TypeVar("_ResultT")

_GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
_GROQ_OPENAI_BASE_URL = "https://api.groq.com/openai/v1"
_RATE_LIMIT_COOLDOWN_SECONDS = 60.0
_QUOTA_OR_AUTH_COOLDOWN_SECONDS = 900.0
_TRANSIENT_ERROR_COOLDOWN_SECONDS = 30.0
_QUOTA_HTTP_STATUS_CODES = frozenset({402, 403})
_AUTH_OR_MODEL_HTTP_STATUS_CODES = frozenset({401, 404})
_TRANSIENT_HTTP_STATUS_CODES = frozenset({408, 500, 502, 503, 504, 529})
_RESPONSE_HTTP_STATUS_CODES = frozenset({400, 422})
_QUOTA_MESSAGE_TOKENS = (
    "resource_exhausted",
    "insufficient_quota",
    "exceeded your current quota",
    "quota exceeded",
    "out of credits",
    "credit balance",
    "billing",
    "payment required",
    "limit: 0",
    "daily limit",
    "free_tier",
    "spending cap",
)
_AUTH_OR_MODEL_MESSAGE_TOKENS = (
    "api_key_invalid",
    "invalid api key",
    "invalid_api_key",
    "model_not_found",
    "model not found",
    "permission_denied",
    "permission denied",
    "api has not been used",
    "user location is not supported",
)
_AUTH_OR_MODEL_CLASS_TOKENS = (
    "authenticationerror",
    "permissiondenied",
    "notfounderror",
)
_RESPONSE_ERROR_CLASS_TOKENS = (
    "badrequesterror",
    "outputparserexception",
    "unprocessableentity",
)
_TRANSIENT_ERROR_NAME_TOKENS = (
    "connecterror",
    "connectionerror",
    "timeout",
    "internalservererror",
    "serviceunavailable",
    "badgateway",
    "readerror",
    "writeerror",
    "remoteprotocolerror",
    "poolerror",
    "sslerror",
)
_RETRY_AFTER_RE = re.compile(
    r"try again in\s+(?:(?P<mins>\d+)m)?(?:(?P<secs>\d+(?:\.\d+)?)s)?",
    re.IGNORECASE,
)

_REQUEST_LLM_PROVIDER: ContextVar[str | None] = ContextVar(
    "sentinelbi_request_llm_provider",
    default=None,
)
_REQUEST_LLM_FAILOVER_FROM: ContextVar[str | None] = ContextVar(
    "sentinelbi_request_llm_failover_from",
    default=None,
)


def reset_request_llm_attribution() -> None:
    """Reset per-request LLM provider attribution for the current async task."""
    _REQUEST_LLM_PROVIDER.set(None)
    _REQUEST_LLM_FAILOVER_FROM.set(None)


def get_request_llm_attribution() -> tuple[str | None, str | None]:
    """Return `(served_provider, failover_from_provider)` for the current async task."""
    return _REQUEST_LLM_PROVIDER.get(), _REQUEST_LLM_FAILOVER_FROM.get()


class LlmQuotaExceededError(RuntimeError):
    """Raised when all configured LLM providers fail due to depleted credits, quota, or auth."""

    def __init__(self, message: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class LlmRateLimitError(RuntimeError):
    """Raised when all configured LLM providers return HTTP 429 rate-limit errors."""

    def __init__(self, message: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class LlmProviderUnavailableError(RuntimeError):
    """Raised when all configured LLM providers fail due to network, timeout, or 5xx errors."""


def is_quota_or_billing_error(exc: BaseException) -> bool:
    """Return True if *exc* represents depleted credits, quota exhaustion, or billing refusal."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, LlmQuotaExceededError):
            return True
        if getattr(cur, "status_code", None) in _QUOTA_HTTP_STATUS_CODES:
            return True
        cls_name = type(cur).__name__.lower()
        if "permissiondenied" in cls_name:
            return True
        msg = str(cur).lower()
        if any(token in msg for token in _QUOTA_MESSAGE_TOKENS):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def is_provider_auth_or_model_error(exc: BaseException) -> bool:
    """Return True if *exc* represents invalid API credentials or an unavailable model ID."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if getattr(cur, "status_code", None) in _AUTH_OR_MODEL_HTTP_STATUS_CODES:
            return True
        cls_name = type(cur).__name__.lower()
        if any(token in cls_name for token in _AUTH_OR_MODEL_CLASS_TOKENS):
            return True
        msg = str(cur).lower()
        if any(token in msg for token in _AUTH_OR_MODEL_MESSAGE_TOKENS):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def is_rate_limit_error(exc: BaseException) -> bool:
    """Return True if *exc* (or its causal chain) represents an upstream HTTP 429 rate limit."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, LlmRateLimitError):
            return True
        if getattr(cur, "status_code", None) == 429:
            return True
        cls_name = type(cur).__name__.lower()
        if "ratelimit" in cls_name:
            return True
        msg = str(cur).lower()
        if "too many requests" in msg or "rate limit" in msg:
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def is_transient_provider_error(exc: BaseException) -> bool:
    """Return True if *exc* (or its causal chain) represents a transient provider/network error."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, (LlmProviderUnavailableError, TimeoutError, ConnectionError)):
            return True
        if getattr(cur, "status_code", None) in _TRANSIENT_HTTP_STATUS_CODES:
            return True
        cls_name = type(cur).__name__.lower()
        if any(token in cls_name for token in _TRANSIENT_ERROR_NAME_TOKENS):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def is_provider_response_error(exc: BaseException) -> bool:
    """Return True if *exc* represents an upstream HTTP 400/422 or schema validation failure."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ValidationError):
            return True
        if getattr(cur, "status_code", None) in _RESPONSE_HTTP_STATUS_CODES:
            return True
        cls_name = type(cur).__name__.lower()
        if any(token in cls_name for token in _RESPONSE_ERROR_CLASS_TOKENS):
            return True
        msg = str(cur).lower()
        if (
            "failed to validate json" in msg
            or "json_validate_failed" in msg
            or "failed_generation" in msg
            or "structured output returned empty" in msg
        ):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _is_json_validation_error(exc: BaseException) -> bool:
    """Return True if *exc* represents an upstream HTTP 400 JSON-schema validation failure."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        msg = str(cur).lower()
        if (
            "failed to validate json" in msg
            or "json_validate_failed" in msg
            or "failed_generation" in msg
        ):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _extract_retry_after_seconds(exc: BaseException) -> float | None:
    """Best-effort parse of retry-after seconds from an upstream 429 exception."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        raw_header = headers.get("retry-after") or headers.get("Retry-After")
        if raw_header:
            try:
                return max(1.0, float(raw_header))
            except ValueError:
                pass
    match = _RETRY_AFTER_RE.search(str(exc))
    if match:
        mins = float(match.group("mins") or 0.0)
        secs = float(match.group("secs") or 0.0)
        total = mins * 60.0 + secs
        if total > 0:
            return total
    return None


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
        max_retries: int = 1,
    ) -> None:
        if not api_key:
            raise ValueError(f"API key is required for {provider_name} LLM provider")
        self._provider_name = provider_name
        self._max_retries = max_retries
        self._chat_model = ChatOpenAI(
            model=model,
            api_key=SecretStr(api_key),
            base_url=base_url,
            temperature=0.0,
            max_completion_tokens=4096,
            timeout=timeout_seconds,
            max_retries=max_retries,
        )

    async def _invoke_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[_SchemaT],
    ) -> _SchemaT:
        messages = [
            ("system", system_prompt),
            ("user", user_prompt),
        ]
        try:
            runnable = self._chat_model.with_structured_output(
                schema,
                method="json_schema",
                strict=True,
            )
            result = await runnable.ainvoke(messages)
        except Exception as exc:
            if not _is_json_validation_error(exc):
                raise
            logger.warning(
                "Provider '%s' rejected strict json_schema output (400); "
                "retrying with relaxed json_schema / json_mode",
                self._provider_name,
            )
            try:
                relaxed = self._chat_model.with_structured_output(
                    schema,
                    method="json_schema",
                    strict=False,
                )
                result = await relaxed.ainvoke(messages)
            except Exception as relaxed_exc:
                if not _is_json_validation_error(relaxed_exc):
                    raise
                schema_fields = ", ".join(schema.model_fields.keys())
                json_mode = self._chat_model.with_structured_output(
                    schema,
                    method="json_mode",
                )
                result = await json_mode.ainvoke(
                    [
                        (
                            "system",
                            f"{system_prompt}\nRespond ONLY with a valid JSON object containing "
                            f"these exact keys: {schema_fields}.",
                        ),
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


class FallbackLlmClient:
    """Resilient multi-provider LLM wrapper with tiered quota, 429, auth, and transient failover."""

    def __init__(
        self,
        providers: list[tuple[str, BiLlmClient]],
        *,
        default_cooldown_seconds: float = _RATE_LIMIT_COOLDOWN_SECONDS,
        quota_cooldown_seconds: float = _QUOTA_OR_AUTH_COOLDOWN_SECONDS,
        transient_cooldown_seconds: float = _TRANSIENT_ERROR_COOLDOWN_SECONDS,
    ) -> None:
        if not providers:
            raise ValueError("FallbackLlmClient requires at least one provider")
        self._providers = providers
        self._default_cooldown = default_cooldown_seconds
        self._quota_cooldown = quota_cooldown_seconds
        self._transient_cooldown = transient_cooldown_seconds
        self._cooldown_until: dict[str, float] = {}
        self._cooldown_reason: dict[str, str] = {}
        self._last_provider_used: str | None = None

    @property
    def provider_names(self) -> list[str]:
        """Return ordered provider names configured in this failover chain."""
        return [name for name, _ in self._providers]

    @property
    def last_provider_used(self) -> str | None:
        """Return the most recent provider name that succeeded across calls."""
        return self._last_provider_used

    def get_failover_status(self) -> dict[str, Any]:
        """Return non-sensitive runtime status of the multi-provider failover chain."""
        now = time.monotonic()
        active_cooldowns: dict[str, dict[str, Any]] = {}
        for name, _ in self._providers:
            until = self._cooldown_until.get(name, 0.0)
            if until > now:
                active_cooldowns[name] = {
                    "remaining_seconds": round(until - now, 1),
                    "reason": self._cooldown_reason.get(name, "unknown"),
                }
        primary_name = self._providers[0][0]
        available = [name for name, _ in self._providers if name not in active_cooldowns]
        if available:
            active_provider = available[0]
        else:
            earliest_idx = min(
                range(len(self._providers)),
                key=lambda idx: (self._cooldown_until.get(self._providers[idx][0], 0.0), idx),
            )
            active_provider = self._providers[earliest_idx][0]
        failover_active = (primary_name in active_cooldowns) or (
            self._last_provider_used is not None and self._last_provider_used != primary_name
        )
        return {
            "primary_provider": primary_name,
            "active_provider": active_provider,
            "last_provider_used": self._last_provider_used,
            "failover_active": failover_active,
            "providers": self.provider_names,
            "cooldowns_active": active_cooldowns,
        }

    async def _call_with_failover(
        self,
        invoke: Callable[[BiLlmClient], Awaitable[_ResultT]],
    ) -> _ResultT:
        now = time.monotonic()
        last_retry_after: float | None = None
        attempted_any = False
        saw_quota_error = False
        saw_rate_limit = False
        saw_transient_error = False

        # Prefer non-cooled-down providers first; if all are in cooldown, probe earliest-expiring
        # provider first so brief 429s recover before probing a credit-exhausted provider.
        active = [
            (name, client)
            for name, client in self._providers
            if self._cooldown_until.get(name, 0.0) <= now
        ]
        if active:
            candidates = active
        else:
            candidates = [
                self._providers[idx]
                for idx in sorted(
                    range(len(self._providers)),
                    key=lambda idx: (self._cooldown_until.get(self._providers[idx][0], 0.0), idx),
                )
            ]

        primary_name = self._providers[0][0]
        for name, client in candidates:
            attempted_any = True
            try:
                result = await invoke(client)
                self._cooldown_until.pop(name, None)
                self._cooldown_reason.pop(name, None)
                self._last_provider_used = name
                _REQUEST_LLM_PROVIDER.set(name)
                _REQUEST_LLM_FAILOVER_FROM.set(primary_name if name != primary_name else None)
                return result
            except Exception as exc:
                if is_quota_or_billing_error(exc):
                    saw_quota_error = True
                    retry_after = _extract_retry_after_seconds(exc)
                    if retry_after is not None:
                        last_retry_after = retry_after
                    cooldown = min(max(retry_after or self._quota_cooldown, 30.0), 86400.0)
                    self._cooldown_until[name] = time.monotonic() + cooldown
                    self._cooldown_reason[name] = "quota_or_billing"
                    logger.warning(
                        "LLM provider '%s' exhausted quota/credits or refused billing (%s); "
                        "cooling down for %.0fs and failing over to next configured provider",
                        name,
                        type(exc).__name__,
                        cooldown,
                    )
                    continue
                if is_provider_auth_or_model_error(exc):
                    saw_quota_error = True
                    cooldown = min(max(self._quota_cooldown, 30.0), 86400.0)
                    self._cooldown_until[name] = time.monotonic() + cooldown
                    self._cooldown_reason[name] = "auth_or_model"
                    logger.warning(
                        "LLM provider '%s' failed auth/model lookup (%s); cooling down for %.0fs "
                        "and failing over to next configured provider",
                        name,
                        type(exc).__name__,
                        cooldown,
                    )
                    continue
                if is_rate_limit_error(exc):
                    saw_rate_limit = True
                    retry_after = _extract_retry_after_seconds(exc)
                    last_retry_after = retry_after
                    cooldown = min(max(retry_after or self._default_cooldown, 10.0), 600.0)
                    self._cooldown_until[name] = time.monotonic() + cooldown
                    self._cooldown_reason[name] = "rate_limit"
                    logger.warning(
                        "LLM provider '%s' rate-limited (HTTP 429); cooling down for %.0fs and "
                        "failing over to next configured provider",
                        name,
                        cooldown,
                    )
                    continue
                if is_transient_provider_error(exc):
                    saw_transient_error = True
                    cooldown = min(max(self._transient_cooldown, 5.0), 120.0)
                    self._cooldown_until[name] = time.monotonic() + cooldown
                    self._cooldown_reason[name] = "transient"
                    logger.warning(
                        "LLM provider '%s' failed with transient error (%s); cooling down for "
                        "%.0fs and failing over to next configured provider",
                        name,
                        type(exc).__name__,
                        cooldown,
                    )
                    continue
                if is_provider_response_error(exc):
                    saw_transient_error = True
                    cooldown = min(max(self._transient_cooldown, 5.0), 120.0)
                    self._cooldown_until[name] = time.monotonic() + cooldown
                    self._cooldown_reason[name] = "response_error"
                    logger.warning(
                        "LLM provider '%s' returned malformed/rejected response (%s); cooling down "
                        "for %.0fs and failing over to next configured provider",
                        name,
                        type(exc).__name__,
                        cooldown,
                    )
                    continue
                raise

        if attempted_any:
            if saw_quota_error and not saw_transient_error and not saw_rate_limit:
                hint = (
                    f" Please retry in ~{int(last_retry_after)}s."
                    if last_retry_after is not None
                    else " Please top up API credits or verify fallback provider keys."
                )
                raise LlmQuotaExceededError(
                    f"All configured LLM providers are out of credits/quota or unauthorized.{hint}",
                    retry_after_seconds=last_retry_after,
                )
            if saw_rate_limit and not saw_transient_error and not saw_quota_error:
                hint = (
                    f" Please retry in ~{int(last_retry_after)}s."
                    if last_retry_after is not None
                    else " Please retry shortly or switch LLM_PROVIDER."
                )
                raise LlmRateLimitError(
                    f"All configured LLM providers are currently rate-limited.{hint}",
                    retry_after_seconds=last_retry_after,
                )
            if saw_quota_error and saw_rate_limit and not saw_transient_error:
                hint = (
                    f" Please retry in ~{int(last_retry_after)}s."
                    if last_retry_after is not None
                    else " Please retry shortly or top up API credits."
                )
                raise LlmQuotaExceededError(
                    f"Configured LLM providers are out of credits or rate-limited.{hint}",
                    retry_after_seconds=last_retry_after,
                )
            if saw_transient_error:
                raise LlmProviderUnavailableError(
                    "All configured LLM providers are currently unreachable or unavailable. "
                    "Please check network connectivity or retry shortly."
                )
        raise LlmRateLimitError("No LLM providers available.")

    async def classify_intent(self, prompt: str, user: UserContext) -> IntentDecision:
        return await self._call_with_failover(lambda client: client.classify_intent(prompt, user))

    async def generate_sql(
        self,
        prompt: str,
        semantic_context: str,
        user: UserContext,
        *,
        prior_error: str | None = None,
        prior_sql: str | None = None,
    ) -> SqlDraft:
        return await self._call_with_failover(
            lambda client: client.generate_sql(
                prompt,
                semantic_context,
                user,
                prior_error=prior_error,
                prior_sql=prior_sql,
            )
        )

    async def synthesize_viz_and_narrative(
        self,
        prompt: str,
        sql: str,
        columns: list[str],
        rows: list[dict[str, Any]],
        finops_summary: str,
    ) -> VizAndNarrative:
        return await self._call_with_failover(
            lambda client: client.synthesize_viz_and_narrative(
                prompt,
                sql,
                columns,
                rows,
                finops_summary,
            )
        )


_DEFAULT_SECONDARY_ORDER: dict[str, tuple[str, ...]] = {
    "gemini": ("groq", "foundry"),
    "groq": ("foundry", "gemini"),
    "foundry": ("gemini", "groq"),
}


def _collect_remote_specs(
    provider: str,
    settings: Settings,
) -> list[tuple[str, str]]:
    """Return configured `(canonical_kind, model_tag)` entries for a single remote provider."""
    if provider in {"foundry", "azure"}:
        if settings.azure_ai_project_endpoint and settings.azure_openai_deployment:
            return [("foundry", settings.azure_openai_deployment)]
        return []
    if provider == "gemini":
        if settings.resolved_gemini_api_key:
            return [("gemini", settings.gemini_model)]
        return []
    if provider == "groq":
        if not settings.groq_api_key:
            return []
        specs = [("groq", settings.groq_model)]
        if settings.groq_fallback_model and settings.groq_fallback_model != settings.groq_model:
            specs.append(("groq_fallback", settings.groq_fallback_model))
        return specs
    return []


def _instantiate_remote_spec(
    kind: str,
    model_name: str,
    settings: Settings,
    *,
    max_retries: int,
) -> tuple[str, BiLlmClient]:
    """Instantiate a single configured remote LLM client spec."""
    if kind == "foundry":
        return (
            "foundry",
            FoundryLlmClient(
                endpoint=settings.azure_ai_project_endpoint or "",
                deployment=model_name,
            ),
        )
    if kind == "gemini":
        return (
            "gemini",
            OpenAICompatibleLlmClient(
                api_key=settings.resolved_gemini_api_key or "",
                model=model_name,
                base_url=_GEMINI_OPENAI_BASE_URL,
                provider_name="gemini",
                max_retries=max_retries,
            ),
        )
    if kind == "groq":
        return (
            "groq",
            OpenAICompatibleLlmClient(
                api_key=settings.groq_api_key or "",
                model=model_name,
                base_url=_GROQ_OPENAI_BASE_URL,
                provider_name="groq",
                max_retries=max_retries,
            ),
        )
    if kind == "groq_fallback":
        provider_label = f"groq:{model_name}"
        return (
            provider_label,
            OpenAICompatibleLlmClient(
                api_key=settings.groq_api_key or "",
                model=model_name,
                base_url=_GROQ_OPENAI_BASE_URL,
                provider_name=provider_label,
                max_retries=max_retries,
            ),
        )
    raise ValueError(f"Unsupported remote LLM spec kind={kind!r}")


def get_llm_client_status(client: BiLlmClient) -> dict[str, Any]:
    """Return non-sensitive runtime provider status for health endpoints and diagnostics."""
    if isinstance(client, FallbackLlmClient):
        return client.get_failover_status()
    if isinstance(client, OpenAICompatibleLlmClient):
        name = client._provider_name
        return {
            "primary_provider": name,
            "active_provider": name,
            "last_provider_used": None,
            "failover_active": False,
            "providers": [name],
            "cooldowns_active": {},
        }
    if isinstance(client, FoundryLlmClient):
        return {
            "primary_provider": "foundry",
            "active_provider": "foundry",
            "last_provider_used": None,
            "failover_active": False,
            "providers": ["foundry"],
            "cooldowns_active": {},
        }
    if isinstance(client, DeterministicLocalLlmClient):
        return {
            "primary_provider": "local",
            "active_provider": "local",
            "last_provider_used": None,
            "failover_active": False,
            "providers": ["local"],
            "cooldowns_active": {},
        }
    name = type(client).__name__
    return {
        "primary_provider": name,
        "active_provider": name,
        "last_provider_used": None,
        "failover_active": False,
        "providers": [name],
        "cooldowns_active": {},
    }


def create_llm_client(settings: Settings) -> BiLlmClient:
    """Instantiate the configured LLM provider with resilient multi-provider failover."""
    provider = settings.llm_provider.lower()
    if provider == "local":
        return DeterministicLocalLlmClient()

    canonical_primary = "foundry" if provider in {"foundry", "azure"} else provider
    if canonical_primary not in _DEFAULT_SECONDARY_ORDER:
        raise ValueError(f"Unsupported LLM_PROVIDER={provider!r}")

    primary_specs = _collect_remote_specs(canonical_primary, settings)
    secondary_order = (
        tuple(
            name for name in settings.resolved_llm_fallback_providers if name != canonical_primary
        )
        if settings.resolved_llm_fallback_providers
        else _DEFAULT_SECONDARY_ORDER[canonical_primary]
    )
    secondary_specs: list[tuple[str, str]] = []
    for secondary_name in secondary_order:
        secondary_specs.extend(_collect_remote_specs(secondary_name, settings))

    if not primary_specs:
        if settings.environment != "development":
            if canonical_primary == "foundry":
                raise ValueError(
                    "LLM_PROVIDER=foundry/azure requires AZURE_AI_PROJECT_ENDPOINT "
                    "and AZURE_OPENAI_DEPLOYMENT"
                )
            if canonical_primary == "gemini":
                raise ValueError("LLM_PROVIDER=gemini requires GEMINI_API_KEY or GOOGLE_API_KEY")
            if canonical_primary == "groq":
                raise ValueError("LLM_PROVIDER=groq requires GROQ_API_KEY")
        if secondary_specs:
            logger.warning(
                "Primary LLM provider '%s' credentials unset in development; "
                "promoting configured fallback provider(s) %s",
                canonical_primary,
                [kind for kind, _ in secondary_specs],
            )
            remote_specs = secondary_specs
        else:
            logger.warning(
                "Primary LLM provider '%s' credentials unset in development; "
                "using DeterministicLocalLlmClient",
                provider,
            )
            return DeterministicLocalLlmClient()
    else:
        remote_specs = primary_specs + secondary_specs

    has_dev_local = settings.environment == "development"
    total_chain_len = len(remote_specs) + (1 if has_dev_local else 0)
    chain: list[tuple[str, BiLlmClient]] = []
    for idx, (kind, model_name) in enumerate(remote_specs):
        # Skip SDK retry backoff when another failover provider is queued immediately behind.
        retries = 0 if (idx + 1) < total_chain_len else 1
        chain.append(_instantiate_remote_spec(kind, model_name, settings, max_retries=retries))

    if has_dev_local:
        chain.append(("local", DeterministicLocalLlmClient()))

    if len(chain) == 1:
        return chain[0][1]

    return FallbackLlmClient(
        chain,
        default_cooldown_seconds=settings.llm_rate_limit_cooldown_seconds,
        quota_cooldown_seconds=settings.llm_quota_cooldown_seconds,
        transient_cooldown_seconds=settings.llm_transient_cooldown_seconds,
    )
