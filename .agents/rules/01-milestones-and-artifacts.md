---
trigger: always_on
description: "Human-in-the-Loop milestone artifact gates: Implementation Plans, Code Diffs, Eval/Load Logs, and Browser QA Recordings."
---

# Milestone Artifacts & HITL Gates

Every SentinelBI milestone MUST produce verifiable Human-in-the-Loop (HITL) artifacts before moving to the next milestone or merging worktrees:

1. **Implementation Plan (before non-trivial edits)**:
   - Use `.agents/skills/plan-milestone/SKILL.md` to document scope, schema/API discoveries (citing `postgres-sentinel-ro`, `azure-readonly`, `context7-docs`, or `github-readonly`), worktree decomposition, verification criteria, and rollback steps.
   - Request user review before modifying multi-file backend, SQL, or UI subsystems.
2. **Code Diffs (at implementation completion)**:
   - Keep diffs scoped to the milestone, pass all `PostToolUse` formatters cleanly, and pass static/unit tests in an isolated worktree or sandbox before review.
   - Never report tests or checks as passing unless observed running after the final edit with zero skipped assertions.
3. **Eval/Load Logs (for BI query, model, or API performance changes)**:
   - Run `.agents/skills/eval-and-load-harness/SKILL.md` and attach deterministic accuracy, p50/p95/p99 latency, throughput, and error-rate logs.
4. **Browser QA Recordings (for UI/dashboard changes)**:
   - Run `.agents/skills/browser-qa-verification/SKILL.md` using the `browser` subagent to record interactive UI flows, verify zero console/network errors, and attach screenshots/recordings for user sign-off.
