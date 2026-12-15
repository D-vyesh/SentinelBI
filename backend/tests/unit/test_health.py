"""Unit tests for the FastAPI health shell, settings validation, and strict dependency policy."""

from __future__ import annotations

import importlib.util
import secrets
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from pytest import MonkeyPatch, raises

from app.core.config import Settings
from app.db.session import to_asyncpg_url, to_libpq_url, to_psycopg_url
from app.main import create_app


async def test_health_endpoint_returns_ok_and_request_id(
    async_client: AsyncClient,
) -> None:
    """Verify /health returns 200 OK with x-request-id header."""
    response = await async_client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "sentinelbi"
    assert "x-request-id" in response.headers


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
