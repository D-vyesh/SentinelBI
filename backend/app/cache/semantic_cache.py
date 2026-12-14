"""RBAC-partitioned Redis 8 + RedisVL semantic cache (4 mandatory Tag pre-filters).

Purpose:
    Provides sub-250ms semantic caching for repeated BI prompts while strictly eliminating
    cross-tenant and cross-clearance cache poisoning via four mandatory RedisVL `Tag` filters.

Responsibilities:
    - Configures RedisVL `SemanticCache` (which unifies async `acheck`/`astore`/`aclear` in
      `redisvl>=0.34`, exported here also as `AsyncSemanticCache`) with `CustomVectorizer`
      bridging SentinelBI's `EmbeddingProvider`.
    - Enforces all four atomic `Tag` pre-filters (`role`, `region_hash`, `pii_cleared`,
      `schema_version`) on every `acheck()` and `astore()` call, failing closed if any tag
      is missing or malformed.
    - Serializes and deserializes structured `CachedBiPayload` records safely via Pydantic v2.

Dependencies:
    - `redisvl`, `pydantic`, `app.governance.personas.UserContext`, and `app.semantic.embeddings`.

Integration:
    Initialized off the event loop in FastAPI `lifespan` (`app.main`), queried in LangGraph
    node 1 (`intent_and_cache`), populated in node 7 (`audit_and_cache`), and verified by
    unit and live Redis 8 security tests.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from typing import Any
from urllib.parse import urlparse, urlunparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redisvl.extensions.cache.llm import SemanticCache
from redisvl.query.filter import FilterExpression, Tag
from redisvl.utils.vectorize import CustomVectorizer

from app.governance.personas import UserContext
from app.semantic.embeddings import EmbeddingProvider

logger = logging.getLogger("sentinelbi.cache.semantic_cache")

# redisvl>=0.34 exposes native async methods (`acheck`, `astore`, `aclear`) directly on
# `SemanticCache`; expose `AsyncSemanticCache` as an explicit alias for callers & docs.
AsyncSemanticCache = SemanticCache

DEFAULT_CACHE_NAME = "sentinelbi_semantic_cache"
DEFAULT_DISTANCE_THRESHOLD = 0.08
DEFAULT_TTL_SECONDS = 900

_SAFE_TAG_VALUE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

RBAC_FILTERABLE_FIELDS: list[dict[str, str]] = [
    {"name": "role", "type": "tag"},
    {"name": "region_hash", "type": "tag"},
    {"name": "pii_cleared", "type": "tag"},
    {"name": "schema_version", "type": "tag"},
]


class CachedBiPayload(BaseModel):
    """Structured BI analytical payload stored inside RedisVL semantic cache entries."""

    model_config = ConfigDict(extra="forbid")

    original_sql: str
    optimized_sql: str
    intent: str = "analytics"
    subplans_removed: int = 0
    estimated_cu_saved_pct: float = 0.0
    rewrites_applied: list[str] = Field(default_factory=list)
    masked_columns: list[str] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, str | int | float | bool | None]] = Field(default_factory=list)
    row_count: int = 0
    chart_title: str = ""
    chart_option: dict[str, Any] = Field(default_factory=dict)
    narrative: str = ""


def _validate_tag_value(field_name: str, value: str) -> str:
    """Reject empty or delimiter-bearing tag values so RediSearch Tag syntax cannot be injected."""
    cleaned = value.strip()
    if not _SAFE_TAG_VALUE_RE.fullmatch(cleaned):
        raise ValueError(f"Unsafe RedisVL RBAC tag value for '{field_name}': {value!r}")
    return cleaned


def build_rbac_tags(user: UserContext, schema_version: str) -> dict[str, str]:
    """Construct validated 4-Tag RBAC metadata dictionary required on every `astore()` call."""
    return {
        "role": _validate_tag_value("role", user.role),
        "region_hash": _validate_tag_value("region_hash", user.region_hash),
        "pii_cleared": _validate_tag_value("pii_cleared", str(user.pii_cleared)),
        "schema_version": _validate_tag_value("schema_version", schema_version),
    }


def build_rbac_filter_expression(user: UserContext, schema_version: str) -> FilterExpression:
    """Construct compound 4-Tag RedisVL pre-filter evaluated before cosine matching."""
    tags = build_rbac_tags(user, schema_version)
    return (
        (Tag("role") == tags["role"])
        & (Tag("region_hash") == tags["region_hash"])
        & (Tag("pii_cleared") == tags["pii_cleared"])
        & (Tag("schema_version") == tags["schema_version"])
    )


def _make_custom_vectorizer(embedding_provider: EmbeddingProvider) -> CustomVectorizer:
    """Wrap SentinelBI's async `EmbeddingProvider` in a zero-network-init `CustomVectorizer`."""
    dims = embedding_provider.dimensions

    def _sync_dim_probe(_text: str) -> list[float]:
        # CustomVectorizer.__init__ calls embed("test") once solely to infer `dims`.
        return [0.0] * dims

    async def _aembed(text: str) -> list[float]:
        return await embedding_provider.embed_query(text)

    async def _aembed_many(texts: list[str]) -> list[list[float]]:
        return await embedding_provider.embed_documents(texts)

    return CustomVectorizer(
        embed=_sync_dim_probe,
        aembed=_aembed,
        aembed_many=_aembed_many,
        dtype="float32",
    )


class RbacSemanticCache:
    """Async 4-Tag RBAC-partitioned semantic cache wrapper over RedisVL `SemanticCache`."""

    def __init__(
        self,
        cache: SemanticCache,
        embedding_provider: EmbeddingProvider,
        *,
        schema_version: str = "v1",
        distance_threshold: float = DEFAULT_DISTANCE_THRESHOLD,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> None:
        self._cache = cache
        self._embedding_provider = embedding_provider
        self._schema_version = _validate_tag_value("schema_version", schema_version)
        self._distance_threshold = distance_threshold
        self._ttl_seconds = ttl_seconds

    @property
    def schema_version(self) -> str:
        """Current semantic schema version tag used for automatic cache invalidation."""
        return self._schema_version

    @classmethod
    async def create(
        cls,
        *,
        redis_url: str,
        embedding_provider: EmbeddingProvider,
        name: str = DEFAULT_CACHE_NAME,
        distance_threshold: float = DEFAULT_DISTANCE_THRESHOLD,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        schema_version: str = "v1",
        overwrite: bool = False,
    ) -> RbacSemanticCache:
        """Create and verify the RedisVL index off the async event loop."""
        normalized_redis_url = redis_url
        if sys.platform == "win32":
            parsed = urlparse(redis_url)
            if (parsed.hostname or "").lower() == "localhost":
                netloc = parsed.netloc.replace("localhost", "127.0.0.1", 1)
                normalized_redis_url = urlunparse(parsed._replace(netloc=netloc))
        vectorizer = _make_custom_vectorizer(embedding_provider)

        def _init_sync() -> SemanticCache:
            return AsyncSemanticCache(
                name=name,
                redis_url=normalized_redis_url,
                distance_threshold=distance_threshold,
                ttl=ttl_seconds,
                vectorizer=vectorizer,
                filterable_fields=RBAC_FILTERABLE_FIELDS,
                overwrite=overwrite,
                create_index=True,
            )

        raw_cache = await asyncio.to_thread(_init_sync)
        return cls(
            raw_cache,
            embedding_provider,
            schema_version=schema_version,
            distance_threshold=distance_threshold,
            ttl_seconds=ttl_seconds,
        )

    async def acheck(
        self,
        prompt: str,
        user: UserContext,
        *,
        distance_threshold: float | None = None,
    ) -> CachedBiPayload | None:
        """Lookup a semantically matching cached response strictly within the user's 4-Tag scope."""
        cleaned = prompt.strip()
        if not cleaned:
            return None

        filter_expr = build_rbac_filter_expression(user, self._schema_version)
        query_vec = await self._embedding_provider.embed_query(cleaned)
        hits = await self._cache.acheck(
            prompt=cleaned,
            vector=query_vec,
            num_results=1,
            filter_expression=filter_expr,
            distance_threshold=(
                distance_threshold if distance_threshold is not None else self._distance_threshold
            ),
        )
        if not hits:
            return None

        raw_response = hits[0].get("response")
        if not isinstance(raw_response, str) or not raw_response:
            return None
        try:
            return CachedBiPayload.model_validate_json(raw_response)
        except ValidationError:
            logger.warning("Ignoring malformed cached payload in RedisVL semantic cache")
            return None

    async def astore(
        self,
        prompt: str,
        payload: CachedBiPayload,
        user: UserContext,
        *,
        ttl_seconds: int | None = None,
    ) -> str:
        """Persist a BI response payload tagged with all four mandatory RBAC `Tag` fields."""
        cleaned = prompt.strip()
        if not cleaned:
            raise ValueError("Cannot store empty prompt in RBAC semantic cache")

        tags = build_rbac_tags(user, self._schema_version)
        query_vec = await self._embedding_provider.embed_query(cleaned)
        return str(
            await self._cache.astore(
                prompt=cleaned,
                response=payload.model_dump_json(),
                vector=query_vec,
                filters=tags,
                ttl=ttl_seconds if ttl_seconds is not None else self._ttl_seconds,
            )
        )

    async def aclear(self) -> None:
        """Flush all entries managed by this semantic cache index."""
        await self._cache.aclear()

    async def aclose(self) -> None:
        """Release underlying sync/async Redis client pools cleanly on shutdown."""
        if getattr(self._cache, "_aindex", None) is not None:
            try:
                await self._cache._aindex.disconnect()
            except Exception:
                logger.debug("Ignoring async RedisVL disconnect error during shutdown")
        try:
            self._cache._index.disconnect()
        except Exception:
            logger.debug("Ignoring sync RedisVL disconnect error during shutdown")
