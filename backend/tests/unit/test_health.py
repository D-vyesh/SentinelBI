"""Unit tests for the FastAPI health shell, settings validation, and strict dependency policy."""

from __future__ import annotations

import importlib.util
import secrets
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from pytest import MonkeyPatch, raises

from app.api.auth import (
    _MAX_TRACKED_CLIENTS,
    _check_rate_limit,
    _failed_attempts,
    _record_failure,
    reset_auth_rate_limiter,
)
from app.core.config import Settings
from app.db.session import to_asyncpg_url, to_libpq_url, to_psycopg_url
from app.governance.auth import verify_persona_token
from app.main import create_app


async def test_health_endpoint_returns_ok_and_request_id(
    async_client: AsyncClient,
) -> None:
    """Verify /health returns 200 OK with x-request-id header and safe LLM status."""
    response = await async_client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "sentinelbi"
    assert "llm_provider" in payload
    assert isinstance(payload["llm_failover_active"], bool)
    assert "x-request-id" in response.headers


async def test_health_endpoint_reports_active_groq_failover_without_leaking_secrets() -> None:
    """Verify /health surfaces active Groq failover state when Gemini is cooling down."""
    from types import SimpleNamespace

    from app.agents.llm import DeterministicLocalLlmClient, FallbackLlmClient
    from app.governance.personas import resolve_persona

    class _QuotaError(Exception):
        status_code = 402

    class _DeadGemini:
        async def classify_intent(self, prompt: str, user: object) -> object:
            raise _QuotaError("out of credits")

        async def generate_sql(self, *args: object, **kwargs: object) -> object:
            raise _QuotaError("out of credits")

        async def synthesize_viz_and_narrative(self, *args: object, **kwargs: object) -> object:
            raise _QuotaError("out of credits")

    fallback = FallbackLlmClient(
        [("gemini", _DeadGemini()), ("groq", DeterministicLocalLlmClient())]  # type: ignore[list-item]
    )
    await fallback.generate_sql("Show revenue", "", resolve_persona("APAC_Manager"))

    test_app = create_app()
    test_app.state.pipeline_deps = SimpleNamespace(llm=fallback)
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["llm_provider"] == "groq"
        assert body["llm_failover_active"] is True
        assert body["llm_chain"] == ["gemini", "groq"]


async def test_request_id_sanitization_rejects_unsafe_header(
    async_client: AsyncClient,
) -> None:
    """Verify invalid x-request-id headers are replaced with a fresh UUID."""
    bad_header = "invalid/id with spaces;drop"
    response = await async_client.get("/health", headers={"x-request-id": bad_header})
    assert response.status_code == 200
    assert response.headers["x-request-id"] != bad_header

    good_header = "req-health-check_01"
    ok_response = await async_client.get("/health", headers={"x-request-id": good_header})
    assert ok_response.headers["x-request-id"] == good_header


def test_settings_resolves_gemini_and_sync_db_aliases(
    monkeypatch: MonkeyPatch,
) -> None:
    """Verify Settings supports GEMINI_API_KEY/GOOGLE_API_KEY and DATABASE_URL_SYNC_COMPAT."""
    s1 = Settings(gemini_api_key="test-gemini-placeholder")
    assert s1.resolved_gemini_api_key == "test-gemini-placeholder"

    s2 = Settings(google_api_key="test-google-placeholder")
    assert s2.resolved_gemini_api_key == "test-google-placeholder"

    monkeypatch.setenv(
        "DATABASE_URL_SYNC_COMPAT",
        "postgresql://sentinel_app:CHANGE_ME@127.0.0.1:5432/sentinelbi",
    )
    s3 = Settings()
    assert s3.database_url_sync_compatible.endswith("@127.0.0.1:5432/sentinelbi")


def test_settings_rejects_placeholder_secrets_in_production() -> None:
    """Verify non-development environments reject CHANGE_ME DB passwords and weak HMAC keys."""
    with raises(ValidationError):
        Settings(environment="production")


def test_forbidden_retired_libraries_not_installed() -> None:
    """Ensure retired 2026 libraries are excluded from the backend environment."""
    assert importlib.util.find_spec("azure.ai.inference") is None
    assert importlib.util.find_spec("sse_starlette") is None
    assert importlib.util.find_spec("sqlglotrs") is None

    pyproject_text = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    assert "azure-ai-inference" not in pyproject_text
    assert "sqlglot[rs]" not in pyproject_text
    assert "sse-starlette" not in pyproject_text


def test_postgres_url_tls_query_normalization() -> None:
    """Verify Azure PostgreSQL `sslmode=require` translates cleanly between asyncpg and psycopg."""
    dummy_pw = secrets.token_hex(8)
    azure_pg = (
        f"postgresql://sentinel_reader:{dummy_pw}"
        "@psql-demo.postgres.database.azure.com:5432/sentinelbi?sslmode=require"
    )
    asyncpg_url = to_asyncpg_url(azure_pg)
    assert asyncpg_url.startswith("postgresql+asyncpg://")
    assert "ssl=require" in asyncpg_url
    assert "sslmode=" not in asyncpg_url

    psycopg_url = to_psycopg_url(asyncpg_url)
    assert psycopg_url.startswith("postgresql+psycopg://")
    assert "sslmode=require" in psycopg_url
    assert "ssl=" not in psycopg_url

    libpq_url = to_libpq_url(asyncpg_url)
    assert libpq_url.startswith("postgresql://")
    assert "sslmode=require" in libpq_url

    lg_settings = Settings(database_url_sync_compatible=asyncpg_url)
    lg_conn = lg_settings.resolved_langgraph_conn_string
    assert lg_conn.startswith("postgresql://")
    assert "sslmode=require" in lg_conn
    assert "ssl=" not in lg_conn
    assert "search_path" in lg_conn


def test_production_settings_cors_and_optional_empty_redis() -> None:
    """Verify explicit HTTPS CORS allowlisting, TLS enforcement, and empty-Redis opt-out."""
    dummy_pg = secrets.token_hex(12)
    dummy_app = secrets.token_hex(12)
    dummy_rd = secrets.token_hex(12)
    dummy_redis = secrets.token_hex(12)
    audit_secret = secrets.token_hex(32)
    auth_secret = secrets.token_hex(32)

    valid_prod = Settings(
        environment="production",
        postgres_password=dummy_pg,
        database_url=(
            f"postgresql+asyncpg://sentinel_app:{dummy_app}"
            "@db.example.com:5432/sentinelbi?ssl=require"
        ),
        database_url_sync_compatible=(
            f"postgresql://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi?sslmode=require"
        ),
        database_uri=(
            f"postgresql://sentinel_reader:{dummy_rd}"
            "@db.example.com:5432/sentinelbi?sslmode=require"
        ),
        audit_hmac_secret=audit_secret,
        api_auth_secret=auth_secret,
        redis_url="",
        cors_allowed_origins="https://swa-sentinelbi.azurestaticapps.net/",
    )
    assert valid_prod.resolved_cors_origins == ["https://swa-sentinelbi.azurestaticapps.net"]

    valid_tls_redis = Settings(
        environment="production",
        postgres_password=dummy_pg,
        database_url=(
            f"postgresql+asyncpg://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi"
        ),
        database_url_sync_compatible=(
            f"postgresql://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi"
        ),
        database_uri=f"postgresql://sentinel_reader:{dummy_rd}@db.example.com:5432/sentinelbi",
        audit_hmac_secret=audit_secret,
        api_auth_secret=auth_secret,
        redis_url=f"rediss://:{dummy_redis}@cache.example.com:6380/0",
    )
    assert valid_tls_redis.redis_url.startswith("rediss://")

    for bad_origin in ("*", "https://*", "https://*.azurestaticapps.net", "https://a.example/x"):
        with raises(ValidationError):
            Settings(
                environment="production",
                postgres_password=dummy_pg,
                database_url=(
                    f"postgresql+asyncpg://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi"
                ),
                database_url_sync_compatible=(
                    f"postgresql://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi"
                ),
                database_uri=(
                    f"postgresql://sentinel_reader:{dummy_rd}@db.example.com:5432/sentinelbi"
                ),
                audit_hmac_secret=audit_secret,
                api_auth_secret=auth_secret,
                redis_url="",
                cors_allowed_origins=bad_origin,
            )

    with raises(ValidationError):
        Settings(
            environment="production",
            postgres_password=dummy_pg,
            database_url=(
                f"postgresql+asyncpg://sentinel_app:{dummy_app}"
                "@db.example.com:5432/sentinelbi?sslmode=disable"
            ),
            database_url_sync_compatible=(
                f"postgresql://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi"
            ),
            database_uri=f"postgresql://sentinel_reader:{dummy_rd}@db.example.com:5432/sentinelbi",
            audit_hmac_secret=audit_secret,
            api_auth_secret=auth_secret,
            redis_url="",
        )

    with raises(ValidationError):
        Settings(
            environment="production",
            postgres_password=dummy_pg,
            database_url=(
                f"postgresql+asyncpg://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi"
            ),
            database_url_sync_compatible=(
                f"postgresql://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi"
            ),
            database_uri=f"postgresql://sentinel_reader:{dummy_rd}@db.example.com:5432/sentinelbi",
            audit_hmac_secret=audit_secret,
            api_auth_secret=auth_secret,
            redis_url=f"redis://:{dummy_redis}@cache.example.com:6379/0",
        )


async def test_cors_middleware_allows_configured_origin_and_blocks_others(
    monkeypatch: MonkeyPatch,
) -> None:
    """Verify explicit CORS headers are returned only for configured Static Web App origins."""
    allowed_origin = "https://swa-sentinelbi.azurestaticapps.net"
    cors_settings = Settings(environment="development", cors_allowed_origins=allowed_origin)
    monkeypatch.setattr("app.main.get_settings", lambda: cors_settings)
    cors_app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=cors_app),
        base_url="http://testserver",
    ) as client:
        ok_resp = await client.options(
            "/health",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert ok_resp.status_code == 200
        assert ok_resp.headers.get("access-control-allow-origin") == allowed_origin

        denied_resp = await client.options(
            "/health",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert denied_resp.headers.get("access-control-allow-origin") is None


def test_cockpit_access_code_validation_rejects_weak_and_reused_values() -> None:
    """Verify COCKPIT_ACCESS_CODE enforces length, placeholder, whitespace, and key separation."""
    dummy_pg = secrets.token_hex(12)
    dummy_app = secrets.token_hex(12)
    dummy_rd = secrets.token_hex(12)
    audit_secret = secrets.token_hex(32)
    auth_secret = secrets.token_hex(32)
    placeholder_code = "_".join(["CHANGE", "ME", "PASSCODE", "123"])

    # Whitespace-only passcode in unauthenticated dev should not trigger key-reuse failure.
    dev_ws = Settings(
        environment="development",
        require_api_auth=False,
        api_auth_secret="",
        audit_hmac_secret="",
        cockpit_access_code="   ",
    )
    assert dev_ws.cockpit_access_code == "   "

    # Enforced auth in dev must also reject <12-char passcodes.
    with raises(ValidationError):
        Settings(
            environment="development",
            require_api_auth=True,
            api_auth_secret=auth_secret,
            audit_hmac_secret=audit_secret,
            cockpit_access_code="too-short",
        )

    for bad_code in ("short", placeholder_code, auth_secret, audit_secret):
        with raises(ValidationError):
            Settings(
                environment="production",
                postgres_password=dummy_pg,
                database_url=(
                    f"postgresql+asyncpg://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi"
                ),
                database_url_sync_compatible=(
                    f"postgresql://sentinel_app:{dummy_app}@db.example.com:5432/sentinelbi"
                ),
                database_uri=(
                    f"postgresql://sentinel_reader:{dummy_rd}@db.example.com:5432/sentinelbi"
                ),
                audit_hmac_secret=audit_secret,
                api_auth_secret=auth_secret,
                redis_url="",
                cockpit_access_code=bad_code,
            )


async def test_auth_session_exchange_and_rate_limiting(
    monkeypatch: MonkeyPatch,
) -> None:
    """Verify passcode login mints valid tokens, rejects attacks, and enforces rate limits."""
    reset_auth_rate_limiter()
    auth_secret = secrets.token_hex(32)
    audit_secret = secrets.token_hex(32)
    passcode = "SentinelPasscode-2026!"

    # Default unauthenticated development mode reports auth_required=False and 503 on exchange.
    unsecured = Settings(environment="development", require_api_auth=False, cockpit_access_code="")
    monkeypatch.setattr("app.api.auth.get_settings", lambda: unsecured)
    monkeypatch.setattr("app.governance.auth.get_settings", lambda: unsecured)
    dev_app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=dev_app),
        base_url="http://testserver",
    ) as client:
        dev_status = await client.get("/api/v1/auth/status")
        assert dev_status.status_code == 200
        assert dev_status.json() == {
            "auth_required": False,
            "passcode_login_enabled": False,
            "environment": "development",
        }
        unconfigured = await client.post(
            "/api/v1/auth/session",
            json={"passcode": passcode, "persona": "Global_VP"},
        )
        assert unconfigured.status_code == 503

    secured = Settings(
        environment="development",
        require_api_auth=True,
        api_auth_secret=auth_secret,
        audit_hmac_secret=audit_secret,
        cockpit_access_code=passcode,
    )
    monkeypatch.setattr("app.api.auth.get_settings", lambda: secured)
    monkeypatch.setattr("app.governance.auth.get_settings", lambda: secured)

    test_app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        status_resp = await client.get("/api/v1/auth/status")
        assert status_resp.status_code == 200
        assert status_resp.json() == {
            "auth_required": True,
            "passcode_login_enabled": True,
            "environment": "development",
        }

        ok_resp = await client.post(
            "/api/v1/auth/session",
            json={"passcode": passcode, "persona": "Global_VP"},
        )
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert body["active_persona"] == "Global_VP"
        assert set(body["persona_tokens"]) >= {
            "Global_VP",
            "APAC_Manager",
            "EMEA_Analyst",
            "Auditor_RO",
        }
        for minted in body["persona_tokens"].values():
            assert int(minted.rsplit(".", 2)[1]) == body["expires_at"]
        verified = verify_persona_token(body["token"], auth_secret)
        assert verified.persona == "Global_VP"

        # Validation rejects invalid personas and empty passcodes cleanly with 422.
        assert (
            await client.post(
                "/api/v1/auth/session",
                json={"passcode": passcode, "persona": "NonExistent_Role"},
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/v1/auth/session",
                json={"passcode": "", "persona": "Global_VP"},
            )
        ).status_code == 422

        # Minted token unlocks protected audit endpoint; APAC_Manager token cannot
        audit_ok = await client.get(
            "/api/v1/audit/verify",
            headers={"Authorization": f"Bearer {body['token']}"},
        )
        assert audit_ok.status_code != 401
        assert audit_ok.status_code != 403

        audit_denied = await client.get(
            "/api/v1/audit/verify",
            headers={"Authorization": f"Bearer {body['persona_tokens']['APAC_Manager']}"},
        )
        assert audit_denied.status_code == 403

        # Non-ASCII Bearer signature must fail closed with HTTP 401 (never 500 TypeError)
        non_ascii_token = f"Global_VP.{body['expires_at']}.h\u00e9llo"
        with raises(ValueError):
            verify_persona_token(non_ascii_token, auth_secret)
        non_ascii_resp = await client.get(
            "/api/v1/audit/verify",
            headers=[(b"authorization", f"Bearer {non_ascii_token}".encode("latin-1"))],
        )
        assert non_ascii_resp.status_code == 401

        # Wrong passcode returns 401 and locks out after 10 failures
        for _ in range(10):
            bad_resp = await client.post(
                "/api/v1/auth/session",
                json={"passcode": "wrong-passcode-attempt", "persona": "Global_VP"},
                headers={"x-forwarded-for": "203.0.113.9"},
            )
            assert bad_resp.status_code == 401

        locked_resp = await client.post(
            "/api/v1/auth/session",
            json={"passcode": passcode, "persona": "Global_VP"},
            headers={"x-forwarded-for": "203.0.113.9"},
        )
        assert locked_resp.status_code == 429

        # Multiple/spoofed x-forwarded-for headers or trailing commas cannot bypass throttling
        spoofed_resp = await client.post(
            "/api/v1/auth/session",
            json={"passcode": passcode, "persona": "Global_VP"},
            headers=[
                ("x-forwarded-for", "198.51.100.77"),
                ("x-forwarded-for", "203.0.113.9, "),
            ],
        )
        assert spoofed_resp.status_code == 429

        # IPv6 /64 subnet rotation shares the same throttle bucket
        for idx in range(10):
            v6_resp = await client.post(
                "/api/v1/auth/session",
                json={"passcode": "wrong-passcode-attempt", "persona": "Global_VP"},
                headers={"x-forwarded-for": f"2001:db8:abcd:1::{idx + 1}"},
            )
            assert v6_resp.status_code == 401
        v6_locked = await client.post(
            "/api/v1/auth/session",
            json={"passcode": passcode, "persona": "Global_VP"},
            headers={"x-forwarded-for": "2001:db8:abcd:1::beef"},
        )
        assert v6_locked.status_code == 429
    reset_auth_rate_limiter()


def test_auth_rate_limiter_eviction_bounds_memory() -> None:
    """Verify check-only calls do not allocate buckets and failures respect _MAX_TRACKED_CLIENTS."""
    reset_auth_rate_limiter()
    _check_rate_limit("203.0.113.1")
    assert "203.0.113.1" not in _failed_attempts

    for idx in range(_MAX_TRACKED_CLIENTS + 25):
        _record_failure(f"198.51.{idx // 256}.{idx % 256}")
    assert len(_failed_attempts) <= _MAX_TRACKED_CLIENTS
    reset_auth_rate_limiter()
