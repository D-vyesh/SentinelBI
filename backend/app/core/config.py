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

import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ROOT_ENV_FILE = _REPO_ROOT / ".env"
_PLACEHOLDER_MARKER = "CHANGE_ME"
_STRICT_HTTPS_ORIGIN_RE = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d+)?$")
_INSECURE_PG_SSL_MODES = frozenset({"disable", "allow", "prefer"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ALLOWED_FALLBACK_LLM_PROVIDERS = frozenset({"foundry", "azure", "gemini", "groq"})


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
    llm_provider: Literal["foundry", "azure", "gemini", "groq", "local"] = "gemini"
    llm_fallback_providers: str = ""
    llm_rate_limit_cooldown_seconds: float = Field(default=60.0, ge=5.0, le=3600.0)
    llm_quota_cooldown_seconds: float = Field(default=900.0, ge=30.0, le=86400.0)
    llm_transient_cooldown_seconds: float = Field(default=30.0, ge=5.0, le=600.0)
    embedding_provider: Literal["auto", "azure", "gemini", "local"] = "auto"
    azure_ai_project_endpoint: str | None = None
    azure_openai_deployment: str | None = None
    azure_openai_embedding_deployment: str = "text-embedding-3-small"
    gemini_api_key: str | None = None
    google_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash"
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 1536
    groq_api_key: str | None = None
    groq_model: str = "openai/gpt-oss-120b"
    groq_fallback_model: str | None = "openai/gpt-oss-20b"

    # Governance, Auth & Semantic Cache settings
    require_api_auth: bool = False
    api_auth_secret: str = ""
    cockpit_access_code: str = ""
    trust_proxy_headers: bool = True
    cors_allowed_origins: str = ""
    semantic_cache_distance_threshold: float = 0.08
    semantic_cache_ttl_seconds: int = 900
    semantic_schema_version: str = "v1"
    sql_firewall_default_limit: int = 1000
    sql_firewall_pii_mode: Literal["mask", "block"] = "mask"

    # Observability
    applicationinsights_connection_string: str | None = None

    @field_validator("llm_fallback_providers")
    @classmethod
    def _validate_llm_fallback_providers(cls, value: str) -> str:
        for raw in value.split(","):
            cleaned = raw.strip().lower()
            if not cleaned:
                continue
            if cleaned not in _ALLOWED_FALLBACK_LLM_PROVIDERS:
                raise ValueError(
                    f"Unsupported provider {cleaned!r} in LLM_FALLBACK_PROVIDERS; "
                    f"allowed: {sorted(_ALLOWED_FALLBACK_LLM_PROVIDERS)}"
                )
        return value

    @model_validator(mode="after")
    def _reject_placeholders_in_non_dev(self) -> Settings:
        auth_active = self.environment != "development" or self.require_api_auth
        if auth_active:
            if len(self.api_auth_secret) < 32 or _PLACEHOLDER_MARKER in self.api_auth_secret:
                raise ValueError(
                    "API_AUTH_SECRET must be at least 32 non-placeholder chars when API auth "
                    "is enforced"
                )
            if self.audit_hmac_secret and _PLACEHOLDER_MARKER in self.audit_hmac_secret:
                raise ValueError(
                    "AUDIT_HMAC_SECRET cannot contain CHANGE_ME when API auth is enforced"
                )
            if self.audit_hmac_secret and self.api_auth_secret == self.audit_hmac_secret:
                raise ValueError(
                    "API_AUTH_SECRET must be cryptographically distinct from AUDIT_HMAC_SECRET"
                )
        stripped_code = self.cockpit_access_code.strip()
        if stripped_code:
            if _PLACEHOLDER_MARKER in stripped_code:
                raise ValueError("COCKPIT_ACCESS_CODE cannot contain CHANGE_ME placeholder")
            if auth_active and len(stripped_code) < 12:
                raise ValueError(
                    "COCKPIT_ACCESS_CODE must be at least 12 characters when API auth is enforced"
                )
            if stripped_code in (self.api_auth_secret, self.audit_hmac_secret):
                raise ValueError(
                    "COCKPIT_ACCESS_CODE must be distinct from API_AUTH_SECRET and "
                    "AUDIT_HMAC_SECRET"
                )

        if self.environment == "development":
            return self

        if self.llm_provider == "local":
            raise ValueError(f"LLM_PROVIDER=local is prohibited in {self.environment}")

        for label, raw_url in (
            ("DATABASE_URL", self.database_url),
            ("DATABASE_URL_SYNC_COMPATIBLE", self.database_url_sync_compatible),
            ("DATABASE_URI", self.database_uri),
        ):
            parsed_db = make_url(raw_url)
            pw = parsed_db.password
            if not pw or _PLACEHOLDER_MARKER in pw:
                raise ValueError(f"{label} must configure a real password in {self.environment}")
            ssl_setting = str(
                parsed_db.query.get("sslmode") or parsed_db.query.get("ssl") or ""
            ).lower()
            if ssl_setting in _INSECURE_PG_SSL_MODES:
                raise ValueError(
                    f"{label} cannot use insecure TLS mode '{ssl_setting}' in {self.environment}"
                )
        if not self.postgres_password or _PLACEHOLDER_MARKER in self.postgres_password:
            raise ValueError(f"POSTGRES_PASSWORD cannot be CHANGE_ME in {self.environment}")
        for label, raw_pw in (
            ("SENTINEL_APP_PASSWORD", self.sentinel_app_password),
            ("SENTINEL_READER_PASSWORD", self.sentinel_reader_password),
        ):
            if raw_pw is not None and (not raw_pw or _PLACEHOLDER_MARKER in raw_pw):
                raise ValueError(f"{label} cannot use placeholder values in {self.environment}")
        if self.database_admin_url:
            parsed_admin = make_url(self.database_admin_url)
            admin_pw = parsed_admin.password
            if not admin_pw or _PLACEHOLDER_MARKER in admin_pw:
                raise ValueError(
                    f"DATABASE_ADMIN_URL must configure a real password in {self.environment}"
                )
            admin_ssl = str(
                parsed_admin.query.get("sslmode") or parsed_admin.query.get("ssl") or ""
            ).lower()
            if admin_ssl in _INSECURE_PG_SSL_MODES:
                raise ValueError(
                    f"DATABASE_ADMIN_URL cannot use insecure TLS mode '{admin_ssl}' "
                    f"in {self.environment}"
                )
        if len(self.audit_hmac_secret) < 32 or _PLACEHOLDER_MARKER in self.audit_hmac_secret:
            raise ValueError(
                f"AUDIT_HMAC_SECRET must be at least 32 non-placeholder chars in {self.environment}"
            )
        if self.redis_url.strip():
            parsed_redis = make_url(self.redis_url)
            redis_pw = parsed_redis.password
            if not redis_pw or _PLACEHOLDER_MARKER in redis_pw:
                raise ValueError(
                    f"REDIS_URL must configure authentication credentials in {self.environment}"
                )
            redis_host = (parsed_redis.host or "").lower()
            if (
                redis_host
                and redis_host not in _LOOPBACK_HOSTS
                and parsed_redis.drivername != "rediss"
            ):
                raise ValueError(
                    f"REDIS_URL must use TLS (rediss://) for remote hosts in {self.environment}"
                )
        for origin in self.resolved_cors_origins:
            if "*" in origin or not _STRICT_HTTPS_ORIGIN_RE.fullmatch(origin):
                raise ValueError(
                    f"CORS_ALLOWED_ORIGINS must use explicit https:// origins without wildcards "
                    f"or paths in {self.environment}"
                )
        return self

    @property
    def resolved_cors_origins(self) -> list[str]:
        """Return parsed, normalized CORS origins (empty list disables cross-origin access)."""
        origins: list[str] = []
        for raw in self.cors_allowed_origins.split(","):
            cleaned = raw.strip().rstrip("/")
            if cleaned:
                origins.append(cleaned)
        return origins

    @property
    def resolved_api_auth_secret(self) -> str:
        """Return dedicated signing secret for API bearer tokens (never reuses audit key)."""
        return self.api_auth_secret

    @property
    def resolved_gemini_api_key(self) -> str | None:
        """Return the configured Gemini API key (supporting GEMINI_API_KEY or GOOGLE_API_KEY)."""
        return self.gemini_api_key or self.google_api_key

    @property
    def resolved_llm_fallback_providers(self) -> list[str]:
        """Return canonical, deduplicated fallback LLM provider names in priority order."""
        ordered: list[str] = []
        seen: set[str] = set()
        for raw in self.llm_fallback_providers.split(","):
            cleaned = raw.strip().lower()
            if not cleaned:
                continue
            canonical = "foundry" if cleaned == "azure" else cleaned
            if canonical not in seen:
                seen.add(canonical)
                ordered.append(canonical)
        return ordered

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

    @property
    def resolved_langgraph_conn_string(self) -> str:
        """Return libpq connection URL scoped to the dedicated `langgraph` checkpoint schema."""
        parsed = make_url(self.database_url_sync_compatible)
        if sys.platform == "win32" and (parsed.host or "").lower() == "localhost":
            parsed = parsed.set(host="127.0.0.1")
        existing_query = dict(parsed.query)
        if "ssl" in existing_query:
            ssl_val = existing_query.pop("ssl")
            existing_query.setdefault("sslmode", ssl_val)
        existing_query.setdefault("options", "-csearch_path=langgraph,public")
        return parsed.set(
            drivername="postgresql",
            query=existing_query,
        ).render_as_string(hide_password=False)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
