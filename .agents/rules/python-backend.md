---
trigger: glob
globs: "backend/**/*.py, backend/pyproject.toml, pyproject.toml"
description: "FastAPI 0.135+ async patterns, LangGraph checkpointing, Azure Monitor OTel import ordering, and structured LLM output rules."
---

# Python Backend & FastAPI Invariants

1. **Azure Monitor OTel Import Order (CRITICAL)**:
   - In `backend/app/main.py`, ALWAYS call `configure_azure_monitor(logger_name="sentinelbi")` when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set BEFORE importing `FastAPI` from `fastapi` (use `import fastapi; configure_azure_monitor(...); app = fastapi.FastAPI(...)`).
   - Never attach duplicate OpenTelemetry log handlers.
2. **Native FastAPI SSE**:
   - Use `from fastapi.sse import EventSourceResponse, ServerSentEvent` on `POST /api/v1/chat/stream` with explicit return annotation `-> AsyncIterable[ServerSentEvent]`.
   - Emit typed event names (`stage_update`, `sql_diff`, `data_rows`, `chart_spec`, `token`, `audit_receipt`, `error`, `done`).
3. **LangGraph Persistence**:
   - Compile the `StateGraph` inside FastAPI lifespan using `async with AsyncPostgresSaver.from_conn_string(settings.database_url_sync_compatible) as checkpointer:` and call `await checkpointer.setup()`.
   - Use `get_stream_writer()` inside nodes to emit live UI stage updates under `stream_mode=["messages", "updates", "custom"]`.
4. **Structured LLM Outputs**:
   - For Intent Classification, NL2SQL Plan, and `ChartSpec` generation, always use `.with_structured_output(PydanticModel, method="json_schema", strict=True)` and define closed-key Pydantic schemas (no open `dict[str, Any]` fields in strict JSON schema mode).
5. **Error Hygiene**:
   - Never leak raw PostgreSQL exceptions, stack traces, or internal connection strings in HTTP 4xx/5xx responses. Correlate every error with an `x-request-id` / OTel trace ID.
6. **Settings, URL Safety & Tooling Hygiene**:
   - Anchor `SettingsConfigDict(env_file=...)` to the repository root via `Path(__file__).resolve().parents[3] / ".env"` (never relative `"../.env"`), and support env-var aliases via `AliasChoices` (e.g., `DATABASE_URL_SYNC_COMPATIBLE` / `DATABASE_URL_SYNC_COMPAT`, `GEMINI_API_KEY` / `GOOGLE_API_KEY`).
   - Construct dynamic database URLs with `sqlalchemy.engine.URL.create(...)` (never raw f-strings), and fail closed via a `@model_validator` outside `development` if DB passwords equal `"CHANGE_ME"` or `len(AUDIT_HMAC_SECRET) < 32`.
   - Keep `src = ["."]` in `backend/pyproject.toml` `[tool.ruff]` so root-CWD `PostToolUse` hooks resolve local `app.*` imports accurately.
