---
trigger: model_decision
description: "Apply when coordinating parallel subagents, /run-workflow scripts, Git worktrees, branches, commits, or GitHub PRs/issues."
---

# Git Worktree & GitHub Hygiene Rules

1. **Isolated Worktrees for Concurrent Edits**:
   - Whenever two or more agents edit files or run conflicting build/test commands concurrently, launch them with `workspace: "branch"` (isolated Git worktree) or `"share"`, either via `invoke_subagent` or `/run-workflow`.
   - Keep read-only research and code-audit agents on `workspace: "inherit"`.
2. **Branch & Merge Discipline**:
   - Ensure `main` has an initial commit before spawning `workspace: "branch"` worktrees.
   - Never run `git push --force`, `git reset --hard` on shared branches, or merge unverified worktree changes without running tests and `security-diff-reviewer` first.
3. **GitHub Read-Only Context**:
   - Query existing PRs, issues, workflow runs, and code conventions via `github-readonly` MCP before opening new branches or proposing PR descriptions.
4. **Scoped Diffs & Clean Worktrees**:
   - Keep commits atomic per milestone and remove temporary scratch artifacts before proposing final diffs for Human-in-the-Loop approval.
