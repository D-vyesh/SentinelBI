---
trigger: manual
description: "Comprehensive SentinelBI milestone release readiness and HITL artifact verification rubric (invoke via @99-release-audit-checklist)."
---

# SentinelBI Milestone Release Audit Checklist

Verify every item below before approving a milestone for merge or release:

- [ ] **Implementation Plan**: Approved plan exists with architecture notes, MCP schema/cloud citations, and rollback strategy.
- [ ] **Code Diff Review**: `security-diff-reviewer` verified zero SQL injection vectors, zero secret leaks, bounded queries, and clean `git diff`.
- [ ] **Formatting & Linting**: All edited files pass `.agents/hooks.json` `PostToolUse` formatting and project lint/type checks with zero warnings suppressed arbitrarily.
- [ ] **Test Suite**: Unit and integration tests ran after the final edit and passed completely (zero skipped assertions).
- [ ] **Eval/Load Log**: Reproducible NL-to-SQL / BI eval accuracy and load latency (`p50`/`p95`/`p99`, error rate) meet milestone thresholds.
- [ ] **Browser QA Recording**: `browser` subagent verified UI flows with zero console/network errors and attached recording/screenshots.
- [ ] **Sandbox & MCP Compliance**: All MCP tools operated strictly read-only (`postgres-sentinel-ro`, `azure-readonly`, `github-readonly`) and all commands respected `Proceed in Sandbox`.
