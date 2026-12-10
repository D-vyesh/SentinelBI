---
name: plan-milestone
description: >-
  Drafts a structured, verifiable Implementation Plan artifact for SentinelBI
  milestones using read-only MCP context before editing code. Use before
  multi-file backend, SQL, Azure, or UI changes. Don't use for single-line
  fixes or pure read-only queries (use postgres-bi-exploration instead).
---

# SentinelBI Milestone Planning Playbook

Use this playbook to produce an **Implementation Plan** artifact for Human-in-the-Loop approval before executing multi-file edits.

## Steps

1. **Gather Read-Only Context (Lazy MCPs)**:
   - Inspect relevant database tables/views/indexes via `postgres-sentinel-ro` (`call_mcp_tool`).
   - Inspect target cloud topology or telemetry via `azure-readonly` if infrastructure is touched.
   - Verify library/framework API signatures via `context7-docs` before proposing code patterns.
   - Check open PRs, issues, or conventions via `github-readonly`.
2. **Decompose Parallel Workstreams**:
   - Identify independent domains (SQL/backend, frontend UI, eval/load harness) that should run in isolated Git worktrees (`workspace: "branch"`) via `.agents/agents/*.md` or `/run-workflow`.
   - Keep dependent or shared-file steps sequential.
3. **Draft the Plan Using Template**:
   - Populate [implementation-plan-template.md](./resources/implementation-plan-template.md) inside the conversation artifact directory (`<appDataDir>/brain/<conversation-id>/implementation_plan.md`) with `RequestFeedback: true` when using `write_file`.
4. **Pause for Human Approval**:
   - Present a concise summary of proposed files, risk level, worktree split, and milestone verification criteria (Code Diff, Eval/Load Log, Browser QA Recording). Do not start broad implementation until approved.
