"""Typed environment settings for SentinelBI.

Purpose:
    Centralizes runtime configuration for PostgreSQL roles, Redis, lakehouse/semantic
    directories, audit HMAC secrets, LLM/embedding providers, and Azure Monitor OTel.

Responsibilities:
    - Loads `.env` from the repository root with alias support for legacy env var names.
    - Enforces fail-closed production/staging validation (rejecting placeholder passwords
      and undersized HMAC secrets).
    - Builds synchronous admin database URLs safely using `sqlalchemy.engine.URL.create`.

Dependencies:
    - `pydantic_settings.BaseSettings` and `sqlalchemy.engine`.

Integration:
    Consumed across API routes, database engine factories, Alembic migrations, CLI tools,
    and `app.main` via the cached `get_settings()` accessor.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ROOT_ENV_FILE = _REPO_ROOT / ".env"
_PLACEHOLDER_MARKER = "CHANGE_ME"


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

    # PostgreSQL local Docker defaults & roles
    postgres_db: str = "sentinelbi"
    postgres_user: str = "postgres"
    postgres_password: str = Field(default="CHANGE_ME")
    postgres_port: int = 5432

    # Database & Cache
    database_admin_url: str | None = None
    database_url: str = "postgresql+asyncpg://sentinel_app:CHANGE_ME@127.0.0.1:5432/sentinelbi"
    database_url_sync_compatible: str = Field(
        default="postgresql://sentinel_app:CHANGE_ME@127.0.0.1:5432/sentinelbi",
        validation_alias=AliasChoices(
            "DATABASE_URL_SYNC_COMPATIBLE",
            "DATABASE_URL_SYNC_COMPAT",
        ),
    )
    database_uri: str = "postgresql://sentinel_reader:CHANGE_ME@127.0.0.1:5432/sentinelbi"
    sentinel_app_password: str | None = None
    sentinel_reader_password: str | None = None
    redis_url: str = "redis://127.0.0.1:6379/0"

    # Lakehouse local catalog & storage
    lakehouse_dir: Path = _REPO_ROOT / "lakehouse"
    semantic_dir: Path = _REPO_ROOT / "semantic"

    # Audit ledger secret (populated via AUDIT_HMAC_SECRET env var)
    audit_hmac_secret: str = ""

    # LLM & embedding providers
    llm_provider: Literal["azure", "gemini", "groq"] = "gemini"
    embedding_provider: Literal["auto", "azure", "gemini", "local"] = "auto"
    azure_ai_project_endpoint: str | None = None
    azure_openai_deployment: str | None = None
    azure_openai_embedding_deployment: str = "text-embedding-3-small"
    gemini_api_key: str | None = None
    google_api_key: str | None = None
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 1536
    groq_api_key: str | None = None

    # Observability
    applicationinsights_connection_string: str | None = None

    @model_validator(mode="after")
    def _reject_placeholders_in_non_dev(self) -> Settings:
        if self.environment == "development":
            return self
        for label, raw_url in (
            ("DATABASE_URL", self.database_url),
            ("DATABASE_URL_SYNC_COMPATIBLE", self.database_url_sync_compatible),
            ("DATABASE_URI", self.database_uri),
        ):
            pw = make_url(raw_url).password
            if not pw or pw == _PLACEHOLDER_MARKER:
                raise ValueError(f"{label} must configure a real password in {self.environment}")
        if not self.postgres_password or self.postgres_password == _PLACEHOLDER_MARKER:
            raise ValueError(f"POSTGRES_PASSWORD cannot be CHANGE_ME in {self.environment}")
        if len(self.audit_hmac_secret) < 32:
            raise ValueError(
                f"AUDIT_HMAC_SECRET must be at least 32 characters in {self.environment}"
            )
        return self

    @property
    def resolved_gemini_api_key(self) -> str | None:
        """Return the configured Gemini API key (supporting GEMINI_API_KEY or GOOGLE_API_KEY)."""
        return self.gemini_api_key or self.google_api_key

    @property
    def resolved_database_admin_url(self) -> str:
        """Return synchronous psycopg admin URL for migrations and seeding."""
        if self.database_admin_url:
            return self.database_admin_url
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password,
            host="127.0.0.1",
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
