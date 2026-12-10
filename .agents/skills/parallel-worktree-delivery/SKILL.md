---
name: parallel-worktree-delivery
description: >-
  Coordinates specialized .agents/agents/*.md subagents and /run-workflow
  Python scripts across isolated Git worktrees for parallel SentinelBI
  delivery. Use for multi-stream features or parallel file audits. Don't use
  for simple single-file edits.
---

# Parallel Worktree Delivery Playbook

Use this playbook when splitting a SentinelBI milestone across parallel implementation, evaluation, and review workstreams.

## Decision Guide

- **Single independent background task**: Use `invoke_subagent` with a custom `.agents/agents/*.md` type (`workspace: "branch"` if editing files, `"inherit"` if read-only).
- **Fan-out over N modules / staged review-fix pipelines**: Use `/run-workflow` (or `run_workflow` tool) with reusable scripts in `.agents/workflows/*.py`.
- **Interactive peer collaboration on shared interfaces**: Recommend `/swarm` to the user.

## Steps

1. **Verify Git Commit Readiness**:
   - Confirm `git rev-parse --verify HEAD` succeeds (`branch` worktrees require an existing commit).
2. **Select Appropriate Worktree Mode**:
   - `sql-data-engineer` / `frontend-ui-builder`: `workspace: "branch"` (isolated Git worktree clone so edits and builds never collide).
   - `eval-load-runner`: `workspace: "share"` or `"branch"` (isolated build/eval artifacts).
   - `bi-architect` / `security-diff-reviewer`: `workspace: "inherit"` (read-only planning or review).
3. **Run Reusable `/run-workflow` Pipelines**:
   - Feature fan-out + review: `/run-workflow Run .agents/workflows/parallel_worktree_feature.py`
   - Milestone verification gate: `/run-workflow Run .agents/workflows/milestone_verification_gate.py`
4. **Gate Merges on Verification**:
   - Before integrating any worktree branch back into `main`, verify unit tests, `security-diff-reviewer` sign-off, and HITL artifacts (Implementation Plan, Code Diff, Eval/Load Log, Browser QA Recording).
