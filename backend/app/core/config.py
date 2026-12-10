"""Typed environment settings for SentinelBI."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables or local `.env`."""

    model_config = SettingsConfigDict(
        env_file=_ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "SentinelBI"
    environment: Literal["development", "staging", "production"] = "development"
    log_level: str = "INFO"

    # Database & Cache
    database_url: str = "postgresql+asyncpg://sentinel_app:CHANGE_ME@localhost:5432/sentinelbi"
    database_url_sync_compatible: str = Field(
        default="postgresql://sentinel_app:CHANGE_ME@localhost:5432/sentinelbi",
        validation_alias=AliasChoices(
            "DATABASE_URL_SYNC_COMPATIBLE",
            "DATABASE_URL_SYNC_COMPAT",
        ),
    )
    database_uri: str = "postgresql://sentinel_reader:CHANGE_ME@localhost:5432/sentinelbi"
    redis_url: str = "redis://localhost:6379/0"

    # Audit ledger secret (populated via AUDIT_HMAC_SECRET env var in Phase 1+)
    audit_hmac_secret: str = ""

    # LLM providers
    llm_provider: Literal["azure", "gemini", "groq"] = "gemini"
    azure_ai_project_endpoint: str | None = None
    azure_openai_deployment: str | None = None
    gemini_api_key: str | None = None
    google_api_key: str | None = None
    groq_api_key: str | None = None

    # Observability
    applicationinsights_connection_string: str | None = None

    @property
    def resolved_gemini_api_key(self) -> str | None:
        """Return the configured Gemini API key (supporting GEMINI_API_KEY or GOOGLE_API_KEY)."""
        return self.gemini_api_key or self.google_api_key


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
