"""Unit tests for the FastAPI health shell, settings validation, and strict dependency policy."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from httpx import AsyncClient
from pydantic import ValidationError
from pytest import MonkeyPatch, raises

from app.core.config import Settings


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
