---
name: eval-and-load-harness
description: >-
  Executes deterministic BI/NL-to-SQL accuracy evaluations and latency load
  tests inside isolated sandboxed worktrees, emitting verifiable Eval/Load Log
  artifacts. Use when validating query accuracy, prompt/model changes, or API
  throughput. Don't use for unit test scaffolding or browser UI QA.
---

# SentinelBI Eval & Load Harness Playbook

Use this playbook to produce reproducible **Eval/Load Logs** for Human-in-the-Loop milestone approval.

## Steps

1. **Confirm Sandbox & Non-Production Target**:
   - Verify tests target local fixtures, synthetic seed data, or a dedicated read-only staging endpoint—never run load traffic against production PostgreSQL.
2. **Establish Baseline Before Changes**:
   - Run the evaluation or load suite on the baseline branch/commit first (or compare against the recorded baseline log) using exact command flags, seed, and dataset path.
3. **Execute Candidate Suite After Final Edits**:
   - Run inside the Terminal Sandbox (`Proceed in Sandbox`) or an isolated `eval-load-runner` subagent (`workspace: "share"` or `"branch"`).
   - Capture raw stdout/stderr metrics:
     - **Eval metrics**: total cases, passed, failed, skipped (must be `0` or explicitly justified), SQL validity %, execution accuracy %.
     - **Load metrics**: concurrency, total requests, RPS, error rate %, `p50` / `p95` / `p99` latency (ms).
4. **Emit Verifiable Eval/Load Log Artifact**:
   - Populate [eval-load-log-template.md](./resources/eval-load-log-template.md) and write the artifact to the conversation artifact directory (`UserFacing: true`, `RequestFeedback: false`) with exact observed command output—never extrapolate or omit failures.
