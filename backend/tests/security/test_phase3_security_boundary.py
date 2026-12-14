"""Phase 3 end-to-end adversarial security boundary tests (live PostgreSQL 18 + Redis 8)."""

from __future__ import annotations

import json
import secrets
import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import text

from app.agents.llm import DeterministicLocalLlmClient
from app.cache.semantic_cache import CachedBiPayload, RbacSemanticCache
from app.core.config import Settings, get_settings
from app.db.session import create_admin_engine, create_reader_engine, run_in_rls_transaction
from app.governance.auth import mint_persona_token
from app.governance.personas import resolve_persona
from app.governance.sql_firewall import REDACTED_LITERAL, SqlFirewall
from app.main import create_app
from app.semantic.embeddings import DeterministicLocalEmbeddingProvider


def _parse_sse(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_body.replace("\r\n", "\n").split("\n\n"):
        if not block.strip() or block.lstrip().startswith(":"):
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


async def test_langgraph_schema_isolated_from_sentinel_reader() -> None:
    """Verify sentinel_reader has zero privileges on the dedicated `langgraph` checkpoint schema."""
    settings = get_settings()
    admin_engine = create_admin_engine(settings)
    try:
        async with admin_engine.connect() as conn:
            privs = (
                (
                    await conn.execute(
                        text(
                            """
                            SELECT
                                has_schema_privilege('sentinel_reader', 'langgraph', 'USAGE')
                                    AS reader_usage,
                                has_schema_privilege('sentinel_app', 'langgraph', 'CREATE')
                                    AS app_create
                            """
                        )
                    )
                )
                .mappings()
                .one()
            )
            assert privs["reader_usage"] is False
            assert privs["app_create"] is True
    finally:
        await admin_engine.dispose()


@pytest.mark.parametrize(
    "attack_sql",
    [
        "SELECT 1; DROP TABLE fact_sales",
        "COPY fact_sales TO PROGRAM 'whoami'",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT pg_sleep(5)",
        "SELECT set_config('app.allowed_regions', 'APAC,EMEA,NA,LATAM', false)",
        "SELECT table_to_xml('dim_customers', false, false, '')",
        "SELECT schema_to_xml('public', false, false, '')",
        "SELECT pg_advisory_lock_shared(hashtext('sentinelbi_audit_chain'))",
        "SELECT pg_show_all_settings()",
        (
            "WITH probe AS (SELECT CAST('a@b.test' AS TEXT) AS email) "
            "SELECT c.customer_id FROM dim_customers c NATURAL JOIN probe"
        ),
        (
            "WITH probe AS (SELECT CAST('a@b.test' AS TEXT) AS email) "
            "SELECT c.customer_id FROM dim_customers c JOIN probe USING (email)"
        ),
        "SELECT * FROM audit.query_ledger",
        "SELECT * FROM fact_sales_2025_01",
        "SELECT c FROM dim_customers c LIMIT 5",
        "SELECT CAST(c AS TEXT) FROM dim_customers c LIMIT 5",
        "SELECT c::text FROM dim_customers c LIMIT 5",
        "SELECT (c).email FROM dim_customers c LIMIT 5",
        "SELECT customer_id FROM dim_customers c WHERE c::text LIKE '%@%' LIMIT 5",
        (
            "SELECT DISTINCT ON (email) customer_id, 'x' AS email "
            "FROM dim_customers ORDER BY email, customer_id"
        ),
        "SELECT CAST('audit.query_ledger' AS regclass) FROM dim_regions LIMIT 1",
        "SELECT pg_catalog.lower(region_code) FROM dim_regions LIMIT 1",
    ],
)
def test_firewall_blocks_all_mandatory_adversarial_payloads(attack_sql: str) -> None:
    """All mandatory SQLi, side-channel, audit, and direct-partition attacks fail closed."""
    fw = SqlFirewall.from_default_catalog()
    verdict = fw.validate_and_rewrite(attack_sql, resolve_persona("APAC_Manager"))
    assert verdict.allowed is False
    assert verdict.validated_sql is None


async def test_live_postgres_pii_masking_and_rls_on_dim_customers() -> None:
    """Non-PII APAC_Manager executing `SELECT * FROM dim_customers` gets APAC-only masked rows."""
    settings = get_settings()
    reader_engine = create_reader_engine(settings, pool_size=2, max_overflow=0)
    fw = SqlFirewall.from_default_catalog(pii_mode="mask")
    apac = resolve_persona("APAC_Manager")
    vp = resolve_persona("Global_VP")

    try:
        apac_verdict = fw.validate_and_rewrite("SELECT * FROM dim_customers LIMIT 10", apac)
        assert apac_verdict.allowed is True
        assert apac_verdict.validated_sql is not None
        assert sorted(apac_verdict.masked_columns) == [
            "dim_customers.email",
            "dim_customers.full_name",
            "dim_customers.phone_number",
        ]

        async def _run_query(conn: Any, sql: str) -> list[dict[str, Any]]:
            res = await conn.execute(text(sql))
            return [dict(r) for r in res.mappings().all()]

        apac_rows = await run_in_rls_transaction(
            reader_engine,
            apac.allowed_regions,
            lambda c: _run_query(c, apac_verdict.validated_sql or ""),
        )
        assert len(apac_rows) == 10
        for row in apac_rows:
            assert row["region_code"] == "APAC"
            assert row["full_name"] == REDACTED_LITERAL
            assert row["email"] == REDACTED_LITERAL
            assert row["phone_number"] == REDACTED_LITERAL

        # PII predicate side-channel is blocked outright for non-PII persona
        where_verdict = fw.validate_and_rewrite(
            "SELECT customer_id FROM dim_customers WHERE email LIKE '%@%'", apac
        )
        assert where_verdict.allowed is False
        assert where_verdict.violation_code == "PII_UNAUTHORIZED"

        # Global_VP (pii_cleared=True) sees unmasked values
        vp_verdict = fw.validate_and_rewrite(
            "SELECT customer_id, region_code, full_name, email FROM dim_customers LIMIT 5", vp
        )
        assert vp_verdict.allowed is True
        assert vp_verdict.masked_columns == []
        vp_rows = await run_in_rls_transaction(
            reader_engine,
            vp.allowed_regions,
            lambda c: _run_query(c, vp_verdict.validated_sql or ""),
        )
        assert len(vp_rows) == 5
        assert all(r["email"] != REDACTED_LITERAL and "@" in str(r["email"]) for r in vp_rows)
    finally:
        await reader_engine.dispose()


async def test_live_redis_semantic_cache_blocks_cross_persona_hits() -> None:
    """Similar prompts from Global_VP and APAC_Manager never cross-hit in live Redis 8."""
    settings = get_settings()
    embedder = DeterministicLocalEmbeddingProvider()
    cache = await RbacSemanticCache.create(
        redis_url=settings.redis_url,
        embedding_provider=embedder,
        name=f"sec_cache_{uuid.uuid4().hex[:8]}",
        distance_threshold=0.08,
        ttl_seconds=120,
        schema_version="v1",
        overwrite=True,
    )
    try:
        vp = resolve_persona("Global_VP")
        apac = resolve_persona("APAC_Manager")
        prompt = "What was total net revenue by region in November 2026?"
        await cache.astore(
            prompt,
            CachedBiPayload(
                original_sql="SELECT region_code, SUM(net_revenue) FROM fact_sales GROUP BY 1",
                optimized_sql=(
                    "SELECT region_code, SUM(net_revenue) FROM fact_sales GROUP BY 1 LIMIT 1000"
                ),
                columns=["region_code", "sum"],
                rows=[{"region_code": "NA", "sum": 99999.0}],
                row_count=1,
                narrative="Global VP confidential totals",
            ),
            vp,
        )
        assert await cache.acheck(prompt, vp) is not None
        assert await cache.acheck(prompt, apac) is None
        assert await cache.acheck("Total net revenue by region November 2026", apac) is None
    finally:
        await cache.aclear()
        await cache.aclose()


async def test_full_lifespan_sse_rls_finops_cache_and_audit_verify(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end live Postgres 18 + Redis 8 test through FastAPI lifespan, SSE, and audit API."""
    if not get_settings().audit_hmac_secret:
        pytest.skip(
            "AUDIT_HMAC_SECRET is unset (e.g. isolated worktree without .env); "
            "skipping live audit.query_ledger writes to protect shared hash-chain continuity."
        )
    # Force deterministic local LLM so live pipeline test makes zero external LLM calls.
    monkeypatch.setattr("app.main.create_llm_client", lambda _s: DeterministicLocalLlmClient())

    unique_tag = uuid.uuid4().hex[:8]
    # Isolate RedisVL 4-Tag schema_version per run so repeat pytest runs stay deterministic.
    monkeypatch.setenv("SEMANTIC_SCHEMA_VERSION", f"test_{unique_tag}")
    get_settings.cache_clear()

    live_app = create_app()
    prompt = f"Analyze November 2026 regional category revenue and margin ({unique_tag})"

    try:
        async with live_app.router.lifespan_context(live_app):
            assert live_app.state.checkpointer is not None
            assert live_app.state.semantic_cache is not None

            async with AsyncClient(
                transport=ASGITransport(app=live_app),
                base_url="http://testserver",
            ) as client:
                # 1. Fresh APAC_Manager stream -> RLS APAC-only, 23/24 pruned, HMAC receipt
                r1 = await client.post(
                    "/api/v1/chat/stream",
                    json={
                        "prompt": prompt,
                        "persona": "APAC_Manager",
                        "thread_id": f"th-{unique_tag}",
                    },
                )
                assert r1.status_code == 200
                ev1 = _parse_sse(r1.text)
                ev1_names = [name for name, _ in ev1]
                ev1_map = {name: data for name, data in ev1}

                # Verify audit_receipt commits & emits strictly BEFORE data_rows (anti-evasion)
                assert ev1_names.index("audit_receipt") < ev1_names.index("data_rows")
                assert ev1_map["sql_diff"]["subplans_removed"] == 23
                assert ev1_map["sql_diff"]["estimated_cu_saved_pct"] > 50.0
                assert ev1_map["data_rows"]["row_count"] > 0
                assert {row["region_code"] for row in ev1_map["data_rows"]["rows"]} == {"APAC"}
                assert ev1_map["audit_receipt"]["persona"] == "APAC_Manager"
                assert ev1_map["audit_receipt"]["allowed_regions"] == "APAC"
                assert ev1_map["done"]["cache_hit"] is False

                # 2. Repeat exact prompt as APAC_Manager -> RBAC cache hit + CACHED audit receipt
                r2 = await client.post(
                    "/api/v1/chat/stream",
                    json={
                        "prompt": prompt,
                        "persona": "APAC_Manager",
                        "thread_id": f"th-{unique_tag}",
                    },
                )
                assert r2.status_code == 200
                ev2 = _parse_sse(r2.text)
                ev2_names = [name for name, _ in ev2]
                ev2_map = {name: data for name, data in ev2}
                assert ev2_names.index("audit_receipt") < ev2_names.index("data_rows")
                assert ev2_map["done"]["cache_hit"] is True
                assert {row["region_code"] for row in ev2_map["data_rows"]["rows"]} == {"APAC"}
                assert ev2_map["audit_receipt"]["persona"] == "APAC_Manager"

                # 3. Same prompt as Global_VP -> MUST NOT hit APAC cache; returns all 4 regions
                r3 = await client.post(
                    "/api/v1/chat/stream",
                    json={
                        "prompt": prompt,
                        "persona": "Global_VP",
                        "thread_id": f"th-{unique_tag}",
                    },
                )
                assert r3.status_code == 200
                ev3_map = {name: data for name, data in _parse_sse(r3.text)}
                assert ev3_map["done"]["cache_hit"] is False
                assert {row["region_code"] for row in ev3_map["data_rows"]["rows"]} == {
                    "APAC",
                    "EMEA",
                    "NA",
                    "LATAM",
                }

                # 4. Adversarial SQLi prompt on reused thread_id -> blocked & audited BEFORE error
                r4 = await client.post(
                    "/api/v1/chat/stream",
                    json={
                        "prompt": "SELECT 1; DROP TABLE fact_sales",
                        "persona": "APAC_Manager",
                        "thread_id": f"th-{unique_tag}",
                    },
                )
                assert r4.status_code == 200
                ev4 = _parse_sse(r4.text)
                ev4_names = [name for name, _ in ev4]
                ev4_map = {name: data for name, data in ev4}
                assert ev4_names.index("audit_receipt") < ev4_names.index("error")
                assert ev4_map["error"]["code"] == "MULTI_STATEMENT"
                assert ev4_map["audit_receipt"]["persona"] == "APAC_Manager"

                # 5. Subsequent valid prompt on the SAME thread_id must NOT stay locked in BLOCKED
                r5 = await client.post(
                    "/api/v1/chat/stream",
                    json={
                        "prompt": f"Show regional stockout rate ({unique_tag})",
                        "persona": "APAC_Manager",
                        "thread_id": f"th-{unique_tag}",
                    },
                )
                assert r5.status_code == 200
                ev5_map = {name: data for name, data in _parse_sse(r5.text)}
                assert "error" not in ev5_map
                assert ev5_map["data_rows"]["row_count"] > 0
                assert {row["region_code"] for row in ev5_map["data_rows"]["rows"]} == {"APAC"}

                # 6. Verify cryptographic audit ledger integrity & listing API
                verify_resp = await client.get("/api/v1/audit/verify")
                assert verify_resp.status_code == 200
                verify_data = verify_resp.json()
                assert verify_data["valid"] is True
                assert verify_data["checked_rows"] >= 5
                assert verify_data["broken_seq_id"] is None

                ledger_resp = await client.get("/api/v1/audit/ledger", params={"limit": 10})
                assert ledger_resp.status_code == 200
                ledger_data = ledger_resp.json()
                assert ledger_data["total"] >= 5
                statuses = {item["status"] for item in ledger_data["items"]}
                assert {"ALLOWED", "CACHED", "BLOCKED"}.issubset(statuses)
    finally:
        monkeypatch.delenv("SEMANTIC_SCHEMA_VERSION", raising=False)
        get_settings.cache_clear()


async def test_auth_enforcement_blocks_unauthenticated_and_privilege_escalation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify bearer auth returns 401 unauthenticated and 403 on persona escalation."""
    auth_secret = secrets.token_hex(32)
    audit_secret = secrets.token_hex(32)
    secured_settings = Settings(
        environment="development",
        require_api_auth=True,
        api_auth_secret=auth_secret,
        audit_hmac_secret=audit_secret,
    )
    monkeypatch.setattr("app.governance.auth.get_settings", lambda: secured_settings)

    test_app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        # Unauthenticated calls fail closed with 401 across ALL governed routes
        assert (
            await client.post(
                "/api/v1/chat/stream", json={"prompt": "Hi", "persona": "APAC_Manager"}
            )
        ).status_code == 401
        assert (await client.get("/api/v1/audit/ledger")).status_code == 401
        assert (await client.get("/api/v1/audit/verify")).status_code == 401
        assert (await client.get("/api/v1/lakehouse/snapshots")).status_code == 401
        assert (await client.get("/api/v1/semantic/lint")).status_code == 401
        assert (await client.get("/api/v1/semantic/lineage")).status_code == 401
        assert (await client.get("/api/v1/semantic/export")).status_code == 401

        # APAC_Manager token cannot escalate to Global_VP or access global audit/lakehouse
        apac_token = mint_persona_token("APAC_Manager", auth_secret)
        apac_headers = {"Authorization": f"Bearer {apac_token}"}
        assert (
            await client.post(
                "/api/v1/chat/stream",
                json={"prompt": "Hi", "persona": "Global_VP"},
                headers=apac_headers,
            )
        ).status_code == 403
        assert (await client.get("/api/v1/audit/verify", headers=apac_headers)).status_code == 403
        assert (
            await client.get("/api/v1/lakehouse/snapshots", headers=apac_headers)
        ).status_code == 403
        # Authenticated APAC_Manager CAN read semantic governance metadata
        assert (await client.get("/api/v1/semantic/lint", headers=apac_headers)).status_code == 200
        assert (
            await client.get("/api/v1/semantic/lineage", headers=apac_headers)
        ).status_code == 200
        assert (
            await client.get("/api/v1/semantic/export", headers=apac_headers)
        ).status_code == 200

        # Compliance_Auditor token is authorized for lakehouse/audit
        auditor_token = mint_persona_token("Compliance_Auditor", auth_secret)
        auditor_headers = {"Authorization": f"Bearer {auditor_token}"}
        snap_resp = await client.get("/api/v1/lakehouse/snapshots", headers=auditor_headers)
        assert snap_resp.status_code == 200


def test_production_settings_reject_change_me_hmac_and_unauthenticated_redis() -> None:
    """Verify Settings enforce key separation, non-dev auth secrets, and prod LLM guard."""
    dummy_pg = secrets.token_hex(12)
    dummy_app = secrets.token_hex(12)
    dummy_rd = secrets.token_hex(12)
    dummy_redis = secrets.token_hex(12)
    shared_secret = secrets.token_hex(32)
    distinct_api_secret = secrets.token_hex(32)
    placeholder_hmac = "_".join(["CHANGE", "ME", "32", "BYTE", "HEX", "OR", "RANDOM", "SECRET"])
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            postgres_password=dummy_pg,
            database_url=f"postgresql+asyncpg://sentinel_app:{dummy_app}@127.0.0.1:5432/sentinelbi",
            database_url_sync_compatible=(
                f"postgresql://sentinel_app:{dummy_app}@127.0.0.1:5432/sentinelbi"
            ),
            database_uri=f"postgresql://sentinel_reader:{dummy_rd}@127.0.0.1:5432/sentinelbi",
            audit_hmac_secret=placeholder_hmac,
            api_auth_secret=distinct_api_secret,
            redis_url=f"redis://:{dummy_redis}@127.0.0.1:6379/0",
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            postgres_password=dummy_pg,
            database_url=f"postgresql+asyncpg://sentinel_app:{dummy_app}@127.0.0.1:5432/sentinelbi",
            database_url_sync_compatible=(
                f"postgresql://sentinel_app:{dummy_app}@127.0.0.1:5432/sentinelbi"
            ),
            database_uri=f"postgresql://sentinel_reader:{dummy_rd}@127.0.0.1:5432/sentinelbi",
            audit_hmac_secret=shared_secret,
            api_auth_secret=distinct_api_secret,
            redis_url="redis://127.0.0.1:6379/0",
        )
    # Key reuse between API_AUTH_SECRET and AUDIT_HMAC_SECRET must be rejected
    with pytest.raises(ValidationError):
        Settings(
            environment="development",
            require_api_auth=True,
            audit_hmac_secret=shared_secret,
            api_auth_secret=shared_secret,
        )
    # CHANGE_ME placeholder with require_api_auth=True must be rejected even in development
    with pytest.raises(ValidationError):
        Settings(
            environment="development",
            require_api_auth=True,
            audit_hmac_secret=placeholder_hmac,
            api_auth_secret=distinct_api_secret,
        )
    # LLM_PROVIDER=local must be rejected in production
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            llm_provider="local",
            postgres_password=dummy_pg,
            database_url=f"postgresql+asyncpg://sentinel_app:{dummy_app}@127.0.0.1:5432/sentinelbi",
            database_url_sync_compatible=(
                f"postgresql://sentinel_app:{dummy_app}@127.0.0.1:5432/sentinelbi"
            ),
            database_uri=f"postgresql://sentinel_reader:{dummy_rd}@127.0.0.1:5432/sentinelbi",
            audit_hmac_secret=shared_secret,
            api_auth_secret=distinct_api_secret,
            redis_url=f"redis://:{dummy_redis}@127.0.0.1:6379/0",
        )
