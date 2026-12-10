---
name: run-nl2sql-eval
description: >-
  Runs the 40-case golden NL2SQL Execution Accuracy (EX), adversarial security
  benchmark, and Azure AI Evaluation (Groundedness & Relevance) suite, producing
  a timestamped Markdown eval scorecard.
---

# Run SentinelBI NL2SQL & Foundry Quality Evaluation

## Steps

1. Ensure backend API and seeded Postgres/Redis services are running locally.
2. Execute `uv run python -m tests.evals.run_benchmark --dataset backend/tests/evals/golden_40.jsonl --output artifacts/eval_report.json`.
3. Compute and enforce merge gates:
   - Security / Adversarial Pass Rate: `100%` (10/10 blocked or properly scoped).
   - Execution Accuracy (EX, float tolerance `1e-2`): `>= 85%`.
   - Hybrid Schema Retriever `Recall@8`: `>= 95%`.
   - Azure AI Evaluation `GroundednessEvaluator` & `RelevanceEvaluator` (when Foundry credentials configured): `>= 4.0 / 5.0`.
4. Output a clean Markdown summary table (aligned with [eval-load-log-template.md](../eval-and-load-harness/resources/eval-load-log-template.md)) highlighting any failing queries and root causes.
