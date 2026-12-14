"""Unit and live Redis 8 isolation tests for the 4-Tag RBAC RedisVL Semantic Cache."""

from __future__ import annotations

import uuid

import pytest

from app.cache.semantic_cache import (
    RBAC_FILTERABLE_FIELDS,
    CachedBiPayload,
    RbacSemanticCache,
    build_rbac_filter_expression,
    build_rbac_tags,
)
from app.core.config import get_settings
from app.governance.personas import resolve_persona
from app.semantic.embeddings import DeterministicLocalEmbeddingProvider


def test_rbac_filter_and_tags_include_all_four_mandatory_fields() -> None:
    apac = resolve_persona("APAC_Manager")
    tags = build_rbac_tags(apac, "v1")
    assert set(tags.keys()) == {"role", "region_hash", "pii_cleared", "schema_version"}
    assert tags["role"] == "regional_manager"
    assert tags["pii_cleared"] == "False"
    assert tags["schema_version"] == "v1"

    field_names = {f["name"] for f in RBAC_FILTERABLE_FIELDS}
    assert field_names == {"role", "region_hash", "pii_cleared", "schema_version"}

    expr_str = str(build_rbac_filter_expression(apac, "v1"))
    for key in ("role", "region_hash", "pii_cleared", "schema_version"):
        assert f"@{key}:" in expr_str


def test_rbac_tags_reject_unsafe_schema_version() -> None:
    vp = resolve_persona("Global_VP")
    with pytest.raises(ValueError, match="Unsafe RedisVL RBAC tag"):
        build_rbac_tags(vp, "v1|evil")


async def test_live_redis_rbac_semantic_cache_isolates_personas_and_schema_versions() -> None:
    """Identical prompts from Global_VP and APAC_Manager must NEVER cross-hit in Redis 8."""
    settings = get_settings()
    embedder = DeterministicLocalEmbeddingProvider()
    index_name = f"test_sentinel_cache_{uuid.uuid4().hex[:8]}"
    cache = await RbacSemanticCache.create(
        redis_url=settings.redis_url,
        embedding_provider=embedder,
        name=index_name,
        distance_threshold=0.08,
        ttl_seconds=120,
        schema_version="v1",
        overwrite=True,
    )
    try:
        vp = resolve_persona("Global_VP")
        apac = resolve_persona("APAC_Manager")
        emea = resolve_persona("EMEA_Manager")

        prompt = "Show total net revenue by region for November 2026"
        vp_payload = CachedBiPayload(
            original_sql="SELECT region_code, SUM(net_revenue) FROM fact_sales GROUP BY 1",
            optimized_sql=(
                "SELECT region_code, SUM(net_revenue) FROM fact_sales GROUP BY 1 LIMIT 1000"
            ),
            columns=["region_code", "sum"],
            rows=[
                {"region_code": "APAC", "sum": 100.0},
                {"region_code": "EMEA", "sum": 200.0},
                {"region_code": "NA", "sum": 300.0},
                {"region_code": "LATAM", "sum": 400.0},
            ],
            row_count=4,
            narrative="Global VP cached result",
        )
        await cache.astore(prompt, vp_payload, vp)

        # Same persona gets exact cache hit
        vp_hit = await cache.acheck(prompt, vp)
        assert vp_hit is not None
        assert vp_hit.row_count == 4
        assert vp_hit.narrative == "Global VP cached result"

        # Different persona (same prompt!) MUST get a cache miss
        assert await cache.acheck(prompt, apac) is None
        assert await cache.acheck(prompt, emea) is None

        # Store APAC-scoped response; EMEA (same role, different region_hash) still misses.
        apac_payload = CachedBiPayload(
            original_sql="SELECT region_code, SUM(net_revenue) FROM fact_sales GROUP BY 1",
            optimized_sql=(
                "SELECT region_code, SUM(net_revenue) FROM fact_sales GROUP BY 1 LIMIT 1000"
            ),
            columns=["region_code", "sum"],
            rows=[{"region_code": "APAC", "sum": 100.0}],
            row_count=1,
            narrative="APAC Manager cached result",
        )
        await cache.astore(prompt, apac_payload, apac)

        apac_hit = await cache.acheck(prompt, apac)
        assert apac_hit is not None
        assert apac_hit.row_count == 1
        assert apac_hit.narrative == "APAC Manager cached result"
        assert await cache.acheck(prompt, emea) is None

        # Schema version bump automatically invalidates prior entries
        cache_v2 = RbacSemanticCache(
            cache._cache,
            embedder,
            schema_version="v2",
            distance_threshold=0.08,
            ttl_seconds=120,
        )
        assert await cache_v2.acheck(prompt, vp) is None
    finally:
        await cache.aclear()
        await cache.aclose()
