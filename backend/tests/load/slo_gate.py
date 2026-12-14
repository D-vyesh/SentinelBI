"""Gevent-free LoadFAST SLO evaluation and SSE validation helpers for SentinelBI.

Purpose:
    Separates pure SLO threshold enforcement and SSE frame verification from Locust's
    `gevent.monkey.patch_all()` import side effects so unit tests and CI tooling can
    import and validate LoadFAST gate logic cleanly alongside `pytest` / `asyncio`.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

logger = logging.getLogger("sentinelbi.loadfast")

CACHED_STREAM_NAME = "[cached] POST /api/v1/chat/stream"
ANALYTICAL_STREAM_NAME = "[analytical] POST /api/v1/chat/stream"

MAX_FAIL_RATIO = float(os.getenv("LOADFAST_MAX_FAIL_RATIO", "0.01"))
MAX_CACHED_P95_MS = float(os.getenv("LOADFAST_CACHED_P95_MS", "250.0"))
MAX_ANALYTICAL_P95_MS = float(os.getenv("LOADFAST_ANALYTICAL_P95_MS", "2500.0"))


def parse_sse_frames(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse native FastAPI SSE text frames into `(event_name, json_payload)` pairs."""
    frames: list[tuple[str, dict[str, Any]]] = []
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
            raw_json = "\n".join(data_lines)
            try:
                payload = json.loads(raw_json)
            except json.JSONDecodeError:
                payload = {"raw": raw_json}
            if isinstance(payload, dict):
                frames.append((event_name, payload))
    return frames


def validate_sse_stream_response(
    raw_body: str,
    *,
    allowed_regions: frozenset[str],
    expect_cache_hit: bool | None = None,
) -> tuple[bool, str]:
    """Validate SSE completion, absence of error events, cache flag, and RLS isolation."""
    frames = parse_sse_frames(raw_body)
    if not frames:
        return False, "Empty SSE stream"

    event_map: dict[str, dict[str, Any]] = {}
    for name, payload in frames:
        event_map[name] = payload

    if "error" in event_map:
        err = event_map["error"]
        return False, f"SSE error event: {err.get('code')} - {err.get('message')}"

    if "done" not in event_map:
        return False, "Missing terminal SSE 'done' frame"

    if "audit_receipt" not in event_map:
        return False, "Missing cryptographic 'audit_receipt' frame"

    if expect_cache_hit is True and not bool(event_map["done"].get("cache_hit", False)):
        return False, "Expected RBAC semantic cache hit (cache_hit=True), got cache miss"

    data_rows = event_map.get("data_rows", {}).get("rows", [])
    if isinstance(data_rows, list):
        for row in data_rows:
            if isinstance(row, dict) and "region_code" in row and row["region_code"] is not None:
                region = str(row["region_code"])
                if region not in allowed_regions:
                    return (
                        False,
                        f"RLS leakage: region '{region}' outside {sorted(allowed_regions)}",
                    )

    return True, "ok"


def evaluate_slo_breaches(
    stats: Any,
    *,
    max_fail_ratio: float = MAX_FAIL_RATIO,
    max_cached_p95_ms: float = MAX_CACHED_P95_MS,
    max_analytical_p95_ms: float = MAX_ANALYTICAL_P95_MS,
) -> list[str]:
    """Evaluate LoadFAST SLO gates against Locust `RequestStats` and return breach reasons."""
    breaches: list[str] = []

    total = stats.total
    if total.num_requests <= 0:
        breaches.append("Zero total requests recorded during LoadFAST run.")
        return breaches

    if total.fail_ratio > max_fail_ratio:
        breaches.append(
            f"Failure ratio {total.fail_ratio * 100.0:.2f}% exceeds limit "
            f"{max_fail_ratio * 100.0:.2f}% ({total.num_failures}/{total.num_requests} failed)."
        )

    cached_entry = stats.get(CACHED_STREAM_NAME, "POST")
    if cached_entry is None or cached_entry.num_requests <= 0:
        breaches.append(f"No requests recorded for cached endpoint '{CACHED_STREAM_NAME}'.")
    else:
        cached_p95 = float(cached_entry.get_response_time_percentile(0.95) or 0.0)
        if cached_p95 > max_cached_p95_ms:
            breaches.append(
                f"Cached SSE p95 {cached_p95:.1f}ms exceeds SLO {max_cached_p95_ms:.1f}ms."
            )

    analytical_entry = stats.get(ANALYTICAL_STREAM_NAME, "POST")
    if analytical_entry is None or analytical_entry.num_requests <= 0:
        breaches.append(f"No requests recorded for analytical endpoint '{ANALYTICAL_STREAM_NAME}'.")
    else:
        analytical_p95 = float(analytical_entry.get_response_time_percentile(0.95) or 0.0)
        if analytical_p95 > max_analytical_p95_ms:
            breaches.append(
                f"Analytical SQL SSE p95 {analytical_p95:.1f}ms exceeds SLO "
                f"{max_analytical_p95_ms:.1f}ms."
            )

    return breaches


def apply_slo_exit_code(
    environment: Any,
    *,
    max_fail_ratio: float = MAX_FAIL_RATIO,
    max_cached_p95_ms: float = MAX_CACHED_P95_MS,
    max_analytical_p95_ms: float = MAX_ANALYTICAL_P95_MS,
) -> list[str]:
    """Check LoadFAST SLOs and set `environment.process_exit_code = 1` on any breach."""
    breaches = evaluate_slo_breaches(
        environment.stats,
        max_fail_ratio=max_fail_ratio,
        max_cached_p95_ms=max_cached_p95_ms,
        max_analytical_p95_ms=max_analytical_p95_ms,
    )

    total = environment.stats.total
    cached = environment.stats.get(CACHED_STREAM_NAME, "POST")
    analytical = environment.stats.get(ANALYTICAL_STREAM_NAME, "POST")
    cached_p95 = float(cached.get_response_time_percentile(0.95) or 0.0) if cached else 0.0
    analytical_p95 = (
        float(analytical.get_response_time_percentile(0.95) or 0.0) if analytical else 0.0
    )

    logger.info(
        "LoadFAST Summary: total=%d failures=%d fail_ratio=%.2f%% cached_p95=%.1fms "
        "analytical_p95=%.1fms",
        total.num_requests,
        total.num_failures,
        total.fail_ratio * 100.0,
        cached_p95,
        analytical_p95,
    )

    if breaches:
        for breach in breaches:
            logger.error("LOADFAST SLO BREACH: %s", breach)
        environment.process_exit_code = 1
    else:
        logger.info("LOADFAST SLO GATE PASSED (exit_code=0)")

    return breaches
