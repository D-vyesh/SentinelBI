"""LoadFAST-inspired headless Locust concurrency & latency SLO gate for SentinelBI.

Purpose:
    Simulates 50 concurrent BI personas executing mixed RBAC-cached SSE queries, live
    uncached analytical SQL SSE queries, anomaly feeds, semantic lint checks, and health
    probes against `http://localhost:8000`, enforcing hard CI SLO exit codes via
    `@events.quitting`.

Responsibilities:
    - Pre-warms one canonical prompt per persona on `@events.test_start` so the RBAC
      4-Tag RedisVL semantic cache is deterministically populated before ramp-up.
    - Parses native FastAPI SSE responses end-to-end (`event: done`, zero `event: error`),
      validating cache hit/miss expectations and strict PostgreSQL FORCE RLS region bounds.
    - Enforces LoadFAST CI merge gates in `@events.quitting`:
      - Global failure ratio <= 1.0% (`0.01`)
      - Cached SSE (`[cached] POST /api/v1/chat/stream`) p95 <= 250 ms
      - Analytical SQL SSE (`[analytical] POST /api/v1/chat/stream`) p95 <= 2,500 ms
      Setting `environment.process_exit_code = 1` on any SLO breach.

Usage:
    uv run locust -f tests/load/locustfile.py --headless -u 50 -r 10 --run-time 60s \\
        --host http://localhost:8000 --csv ../artifacts/loadfast
"""

from __future__ import annotations

import logging
import random
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from locust import FastHttpUser, between, events, task
from locust.env import Environment

from tests.load.slo_gate import (
    ANALYTICAL_STREAM_NAME,
    CACHED_STREAM_NAME,
    MAX_ANALYTICAL_P95_MS,
    MAX_CACHED_P95_MS,
    MAX_FAIL_RATIO,
    apply_slo_exit_code,
    validate_sse_stream_response,
)

logger = logging.getLogger("sentinelbi.loadfast")


@dataclass(frozen=True, slots=True)
class PersonaProfile:
    """Simulated BI user persona with expected RLS region scope and warm cache prompt."""

    persona: str
    allowed_regions: frozenset[str]
    warm_prompt: str
    can_view_audit: bool


PERSONA_PROFILES: tuple[PersonaProfile, ...] = (
    PersonaProfile(
        persona="APAC_Manager",
        allowed_regions=frozenset({"APAC"}),
        warm_prompt="LoadFAST warm benchmark: November 2026 APAC category revenue and margin",
        can_view_audit=False,
    ),
    PersonaProfile(
        persona="EMEA_Analyst",
        allowed_regions=frozenset({"EMEA"}),
        warm_prompt="LoadFAST warm benchmark: EMEA store stockout rate and days of supply",
        can_view_audit=False,
    ),
    PersonaProfile(
        persona="Global_VP",
        allowed_regions=frozenset({"APAC", "EMEA", "NA", "LATAM"}),
        warm_prompt="LoadFAST warm benchmark: November 2026 global regional category margin",
        can_view_audit=True,
    ),
    PersonaProfile(
        persona="NA_Manager",
        allowed_regions=frozenset({"NA"}),
        warm_prompt="LoadFAST warm benchmark: November 2026 NA category revenue performance",
        can_view_audit=False,
    ),
    PersonaProfile(
        persona="Auditor_RO",
        allowed_regions=frozenset({"APAC", "EMEA", "NA", "LATAM"}),
        warm_prompt="LoadFAST warm benchmark: detected statistical anomaly alerts by z-score",
        can_view_audit=True,
    ),
)

_ANALYTICAL_TEMPLATES: tuple[str, ...] = (
    "November 2026 category revenue and gross margin breakdown",
    "Nov 2026 regional category revenue and margin FinOps comparison",
    "Active z-score anomaly alerts summary",
)


@events.test_start.add_listener
def warm_rbac_semantic_cache(environment: Environment, **_kwargs: Any) -> None:
    """Pre-warm one canonical prompt per persona before Locust virtual users start."""
    host = (environment.host or "http://127.0.0.1:8000").rstrip("/")
    logger.info("Pre-warming 4-Tag RBAC semantic cache against %s ...", host)
    with httpx.Client(base_url=host, timeout=30.0) as client:
        for profile in PERSONA_PROFILES:
            resp = client.post(
                "/api/v1/chat/stream",
                json={
                    "prompt": profile.warm_prompt,
                    "persona": profile.persona,
                    "thread_id": f"loadfast-warm-{profile.persona.lower()}",
                },
            )
            if resp.status_code != 200:
                logger.warning(
                    "Warm-up failed for persona=%s (HTTP %s)", profile.persona, resp.status_code
                )
    logger.info("RBAC semantic cache pre-warm completed for %d personas.", len(PERSONA_PROFILES))


@events.quitting.add_listener
def enforce_loadfast_slos(environment: Environment, **_kwargs: Any) -> None:
    """Enforce LoadFAST latency & reliability SLO gates (`environment.process_exit_code = 1`)."""
    breaches = apply_slo_exit_code(
        environment,
        max_fail_ratio=MAX_FAIL_RATIO,
        max_cached_p95_ms=MAX_CACHED_P95_MS,
        max_analytical_p95_ms=MAX_ANALYTICAL_P95_MS,
    )
    if breaches:
        environment.process_exit_code = 1


class SentinelBiUser(FastHttpUser):
    """Simulated BI executive/analyst/auditor hitting SentinelBI SSE and REST endpoints."""

    wait_time = between(1.5, 3.5)

    def on_start(self) -> None:
        self.profile: PersonaProfile = random.choice(PERSONA_PROFILES)  # noqa: S311
        self.user_tag = uuid.uuid4().hex[:8]
        self._req_seq = 0

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "X-Sentinel-Persona": self.profile.persona,
        }

    @task(5)
    def stream_cached_bi_query(self) -> None:
        """Repeated persona-scoped BI prompt exercising sub-250ms 4-Tag RBAC cache."""
        self._req_seq += 1
        payload = {
            "prompt": self.profile.warm_prompt,
            "persona": self.profile.persona,
            "thread_id": f"lf-c-{self.user_tag}-{self._req_seq}",
        }
        with self.client.post(
            "/api/v1/chat/stream",
            json=payload,
            headers=self._headers(),
            name=CACHED_STREAM_NAME,
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"HTTP {resp.status_code}")
                return
            ok, reason = validate_sse_stream_response(
                resp.text or "",
                allowed_regions=self.profile.allowed_regions,
                expect_cache_hit=True,
            )
            if not ok:
                resp.failure(reason)
            else:
                resp.success()

    @task(3)
    def stream_live_analytical_sql_query(self) -> None:
        """Cache-busting analytical prompt exercising live Postgres 18 RLS + FinOps + Audit."""
        self._req_seq += 1
        template = random.choice(_ANALYTICAL_TEMPLATES)  # noqa: S311
        # Include multiple distinct nonce tokens so cosine distance exceeds 0.08 (cache miss).
        nonce_tokens = " ".join(f"tok{uuid.uuid4().hex[:6]}" for _ in range(8))
        prompt = f"{template} ({nonce_tokens})"
        payload = {
            "prompt": prompt,
            "persona": self.profile.persona,
            "thread_id": f"lf-a-{self.user_tag}-{self._req_seq}",
        }
        with self.client.post(
            "/api/v1/chat/stream",
            json=payload,
            headers=self._headers(),
            name=ANALYTICAL_STREAM_NAME,
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"HTTP {resp.status_code}")
                return
            ok, reason = validate_sse_stream_response(
                resp.text or "",
                allowed_regions=self.profile.allowed_regions,
                expect_cache_hit=False,
            )
            if not ok:
                resp.failure(reason)
            else:
                resp.success()

    @task(1)
    def list_rls_anomalies(self) -> None:
        """Fetch RLS-scoped proactive statistical anomalies."""
        with self.client.get(
            "/api/v1/anomalies",
            headers={"X-Sentinel-Persona": self.profile.persona},
            name="GET /api/v1/anomalies",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"HTTP {resp.status_code}")
                return
            try:
                body = resp.json()
                items = body.get("items", [])
                for item in items:
                    if item.get("region_code") not in self.profile.allowed_regions:
                        resp.failure(f"Anomaly RLS leak: {item.get('region_code')}")
                        return
                resp.success()
            except Exception as exc:
                resp.failure(f"Invalid anomalies JSON: {exc}")

    @task(1)
    def fetch_semantic_lint(self) -> None:
        """Fetch CertyFAST governance scorecard."""
        with self.client.get(
            "/api/v1/semantic/lint",
            headers={"X-Sentinel-Persona": self.profile.persona},
            name="GET /api/v1/semantic/lint",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"HTTP {resp.status_code}")
                return
            try:
                body = resp.json()
                if not body.get("passed"):
                    resp.failure(f"CertyFAST failed: score={body.get('health_score')}")
                    return
                resp.success()
            except Exception as exc:
                resp.failure(f"Invalid semantic lint JSON: {exc}")

    @task(1)
    def check_health(self) -> None:
        """Liveness health probe."""
        with self.client.get("/health", name="GET /health", catch_response=True) as resp:
            if resp.status_code != 200:
                resp.failure(f"HTTP {resp.status_code}")
            else:
                resp.success()
