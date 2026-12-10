---
name: run-loadfast-ci
description: >-
  Executes the LoadFAST-inspired headless Locust concurrency benchmark (50
  concurrent BI users) against SentinelBI and validates p95 latency and failure
  rate SLO gates.
---

# Run LoadFAST Concurrency & Latency Regression Gate

## Steps

1. Verify FastAPI backend is running on `http://localhost:8000` with `uv run uvicorn app.main:app --workers 2`.
2. Execute headless Locust run:
   ```bash
   uv run locust -f backend/tests/load/locustfile.py --headless -u 50 -r 10 --run-time 60s --host http://localhost:8000 --csv artifacts/loadfast
   ```
3. Verify Locust exits with code `0` (failure ratio `<= 1%`, cached `p95 <= 250ms`, analytical SQL `p95 <= 2,500ms`).
4. If exit code is `1`, inspect `artifacts/loadfast_stats.csv` and PostgreSQL slow query plans to diagnose bottlenecks, and record telemetry in an Eval/Load Log artifact.
