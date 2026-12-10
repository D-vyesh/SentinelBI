---
trigger: model_decision
description: "Apply when running BI query evaluations, NL-to-SQL accuracy benchmarks, latency/load tests, or generating Eval/Load Logs."
---

# BI Eval & Load Testing Rules

1. **Deterministic Eval Hygiene**:
   - Pin dataset paths, seed values, model identifiers, and prompt/schema versions in every eval run so results are reproducible across Git worktrees.
   - Always compare candidate changes against an explicit baseline run; report exact pass/fail counts, execution-accuracy %, SQL-validity %, and failure categories without hiding skipped cases.
2. **Load & Latency Benchmarks**:
   - Report concurrency level, total request count, error rate (HTTP 4xx/5xx & timeouts), and `p50` / `p95` / `p99` latencies in milliseconds.
   - Never target production databases or live external APIs during load tests—run against sandboxed local fixtures, staging endpoints, or mocked read replicas.
3. **Verifiable Artifact Output**:
   - Write structured Eval/Load Logs (`.agents/skills/eval-and-load-harness/resources/eval-load-log-template.md`) summarizing command executed, git SHA/worktree, environment, raw metrics, and pass/fail gate verdict.
