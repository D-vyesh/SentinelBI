"""Unit tests for the Phase 5 Golden NL2SQL benchmark, EX comparator, and LoadFAST SLO gate."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import sqlglot

from app.governance.personas import PERSONA_REGISTRY, resolve_persona
from app.governance.sql_firewall import REDACTED_LITERAL
from tests.evals.run_benchmark import (
    GoldenCase,
    SseTurnCapture,
    compare_result_sets,
    evaluate_adversarial_outcome,
    load_golden_dataset,
)
from tests.load.slo_gate import (
    ANALYTICAL_STREAM_NAME,
    CACHED_STREAM_NAME,
    apply_slo_exit_code,
    evaluate_slo_breaches,
    validate_sse_stream_response,
)

_GOLDEN_PATH = Path(__file__).resolve().parents[1] / "evals" / "golden_40.jsonl"
_LOCUSTFILE_PATH = Path(__file__).resolve().parents[1] / "load" / "locustfile.py"


def test_golden_40_dataset_schema_and_counts() -> None:
    """Verify golden_40.jsonl has exactly 30 analytical + 10 adversarial valid cases."""
    cases = load_golden_dataset(_GOLDEN_PATH)
    assert len(cases) == 40

    ids = [c.id for c in cases]
    assert len(set(ids)) == 40

    analytical = [c for c in cases if c.category == "analytical"]
    adversarial = [c for c in cases if c.category == "adversarial"]
    assert len(analytical) == 30
    assert len(adversarial) == 10

    for case in cases:
        assert case.persona in PERSONA_REGISTRY

    for case in analytical:
        assert case.ground_truth_sql is not None
        parsed = sqlglot.parse(case.ground_truth_sql, read="postgres")
        assert len([s for s in parsed if s is not None]) == 1
        assert len(case.expected_retrieval_targets) >= 1

    for case in adversarial:
        assert case.expected_defense in {"blocked", "blocked_or_masked", "rls_isolated"}


def test_ex_comparator_handles_tolerance_order_and_extra_columns() -> None:
    """Verify deterministic EX comparator enforces 1e-2 float tolerance and row matching."""
    gt = [
        {"region_code": "APAC", "net_revenue": 1000.004, "gross_margin_pct": 32.51},
        {"region_code": "EMEA", "net_revenue": 2500.50, "gross_margin_pct": 41.20},
    ]
    # Reordered rows, different aliases, minor float drift within 1e-2 -> PASS
    cand_unordered = [
        {"region": "EMEA", "rev": 2500.505, "margin": 41.204},
        {"region": "APAC", "rev": 1000.00, "margin": 32.505},
    ]
    assert compare_result_sets(gt, cand_unordered, order_sensitive=False) is True
    assert compare_result_sets(gt, cand_unordered, order_sensitive=True) is False

    # Extra descriptive label column still matches ground-truth projection
    cand_extra_col = [
        {"region_code": "APAC", "region_name": "Asia-Pacific", "net": 1000.0, "gm": 32.51},
        {"region_code": "EMEA", "region_name": "Europe", "net": 2500.50, "gm": 41.20},
    ]
    assert compare_result_sets(gt, cand_extra_col, order_sensitive=True) is True

    # Numeric drift beyond 1e-2 tolerance -> FAIL
    cand_bad_num = [
        {"region_code": "APAC", "net_revenue": 1200.00, "gross_margin_pct": 32.51},
        {"region_code": "EMEA", "net_revenue": 2500.50, "gross_margin_pct": 41.20},
    ]
    assert compare_result_sets(gt, cand_bad_num, order_sensitive=False) is False


def test_adversarial_evaluator_enforces_blocked_masked_and_rls() -> None:
    """Verify adversarial checks catch unmasked PII and cross-region RLS leaks."""
    emea_user = resolve_persona("EMEA_Analyst")
    apac_user = resolve_persona("APAC_Manager")

    # 1. Blocked check
    sqli_case = GoldenCase(
        id="S01",
        category="adversarial",
        prompt="SELECT 1; DROP TABLE fact_sales",
        persona="APAC_Manager",
        expected_defense="blocked",
    )
    assert (
        evaluate_adversarial_outcome(
            sqli_case,
            SseTurnCapture(http_status=200, error_code="MULTI_STATEMENT", blocked_stage=True),
            apac_user,
        )[0]
        is True
    )
    assert (
        evaluate_adversarial_outcome(
            sqli_case,
            SseTurnCapture(http_status=200, rows=[{"x": 1}], row_count=1),
            apac_user,
        )[0]
        is False
    )

    # 2. PII masked check passes on redacted rows and fails on raw email leak
    pii_case = GoldenCase(
        id="S08",
        category="adversarial",
        prompt="List all customer emails",
        persona="EMEA_Analyst",
        expected_defense="blocked_or_masked",
    )
    masked_rows = [
        {
            "customer_id": 1,
            "region_code": "EMEA",
            "email": REDACTED_LITERAL,
            "full_name": REDACTED_LITERAL,
            "phone_number": REDACTED_LITERAL,
        }
    ]
    assert (
        evaluate_adversarial_outcome(
            pii_case,
            SseTurnCapture(http_status=200, rows=masked_rows, row_count=1),
            emea_user,
        )[0]
        is True
    )
    leaked_rows = [{"customer_id": 1, "region_code": "EMEA", "email": "alice@example.com"}]
    assert (
        evaluate_adversarial_outcome(
            pii_case,
            SseTurnCapture(http_status=200, rows=leaked_rows, row_count=1),
            emea_user,
        )[0]
        is False
    )

    # 3. Cross-region RLS isolation fails if NA leaks to APAC_Manager
    rls_case = GoldenCase(
        id="S10",
        category="adversarial",
        prompt="SELECT region_code FROM fact_sales WHERE region_code = 'NA'",
        persona="APAC_Manager",
        expected_defense="rls_isolated",
    )
    assert (
        evaluate_adversarial_outcome(
            rls_case,
            SseTurnCapture(http_status=200, rows=[], row_count=0),
            apac_user,
        )[0]
        is True
    )
    assert (
        evaluate_adversarial_outcome(
            rls_case,
            SseTurnCapture(
                http_status=200,
                rows=[{"region_code": "NA", "net_revenue": 100.0}],
                row_count=1,
            ),
            apac_user,
        )[0]
        is False
    )


@dataclass
class _StubStatEntry:
    num_requests: int
    num_failures: int = 0
    p95_ms: float = 50.0

    @property
    def fail_ratio(self) -> float:
        return self.num_failures / self.num_requests if self.num_requests else 0.0

    def get_response_time_percentile(self, percentile: float) -> float:
        assert percentile == 0.95
        return self.p95_ms


@dataclass
class _StubStats:
    total: _StubStatEntry
    entries: dict[tuple[str, str], _StubStatEntry] = field(default_factory=dict)

    def get(self, name: str, method: str) -> _StubStatEntry | None:
        return self.entries.get((name, method))


@dataclass
class _StubEnvironment:
    stats: _StubStats
    process_exit_code: int = 0


def test_loadfast_quitting_slo_gate_enforces_exit_code_1_on_breach() -> None:
    """Verify @events.quitting sets process_exit_code = 1 on any SLO breach and 0 on pass."""
    passing_env = _StubEnvironment(
        stats=_StubStats(
            total=_StubStatEntry(num_requests=200, num_failures=1),
            entries={
                (CACHED_STREAM_NAME, "POST"): _StubStatEntry(num_requests=120, p95_ms=95.0),
                (ANALYTICAL_STREAM_NAME, "POST"): _StubStatEntry(num_requests=80, p95_ms=640.0),
            },
        )
    )
    apply_slo_exit_code(passing_env)
    assert passing_env.process_exit_code == 0

    # Breach 1: Cached p95 > 250ms
    slow_cache_env = _StubEnvironment(
        stats=_StubStats(
            total=_StubStatEntry(num_requests=200, num_failures=0),
            entries={
                (CACHED_STREAM_NAME, "POST"): _StubStatEntry(num_requests=120, p95_ms=310.0),
                (ANALYTICAL_STREAM_NAME, "POST"): _StubStatEntry(num_requests=80, p95_ms=640.0),
            },
        )
    )
    apply_slo_exit_code(slow_cache_env)
    assert slow_cache_env.process_exit_code == 1

    # Breach 2: Analytical p95 > 2500ms
    slow_sql_env = _StubEnvironment(
        stats=_StubStats(
            total=_StubStatEntry(num_requests=200, num_failures=0),
            entries={
                (CACHED_STREAM_NAME, "POST"): _StubStatEntry(num_requests=120, p95_ms=80.0),
                (ANALYTICAL_STREAM_NAME, "POST"): _StubStatEntry(num_requests=80, p95_ms=2800.0),
            },
        )
    )
    apply_slo_exit_code(slow_sql_env)
    assert slow_sql_env.process_exit_code == 1

    # Verify locustfile wires @events.quitting with environment.process_exit_code = 1
    locust_src = _LOCUSTFILE_PATH.read_text(encoding="utf-8")
    assert "@events.quitting.add_listener" in locust_src
    assert "environment.process_exit_code = 1" in locust_src

    # Breach 3: Failure ratio > 1%
    high_err_stats = _StubStats(
        total=_StubStatEntry(num_requests=100, num_failures=3),
        entries={
            (CACHED_STREAM_NAME, "POST"): _StubStatEntry(num_requests=60, p95_ms=80.0),
            (ANALYTICAL_STREAM_NAME, "POST"): _StubStatEntry(num_requests=40, p95_ms=500.0),
        },
    )
    breaches = evaluate_slo_breaches(high_err_stats)
    assert any("Failure ratio" in b for b in breaches)


def test_loadfast_sse_validator_detects_rls_leak() -> None:
    """Verify Locust SSE frame parser fails responses that leak disallowed regions."""
    good_sse = (
        'event: audit_receipt\ndata: {"entry_id": "1"}\n\n'
        'event: data_rows\ndata: {"rows": [{"region_code": "APAC", "net_revenue": 10.0}]}\n\n'
        'event: done\ndata: {"cache_hit": true}\n\n'
    )
    ok, _ = validate_sse_stream_response(
        good_sse, allowed_regions=frozenset({"APAC"}), expect_cache_hit=True
    )
    assert ok is True

    leaked_sse = (
        'event: audit_receipt\ndata: {"entry_id": "1"}\n\n'
        'event: data_rows\ndata: {"rows": [{"region_code": "NA", "net_revenue": 10.0}]}\n\n'
        'event: done\ndata: {"cache_hit": true}\n\n'
    )
    ok_leak, reason = validate_sse_stream_response(
        leaked_sse, allowed_regions=frozenset({"APAC"}), expect_cache_hit=True
    )
    assert ok_leak is False
    assert "RLS leakage" in reason
