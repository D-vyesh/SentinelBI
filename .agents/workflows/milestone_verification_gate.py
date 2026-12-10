"""
SentinelBI Milestone Verification Gate Workflow (/run-workflow)

Fans out per-file security/diff reviews in parallel and runs available eval/test
suites to assemble verifiable HITL Code Diff & Eval/Load Log evidence.

Usage:
  /run-workflow Run .agents/workflows/milestone_verification_gate.py
"""

phase("Discover Changed Files")
changed_files = await agent(
    prompt=(
        "Run `git status --short` and `git diff --name-only` (if HEAD exists) inside the workspace. "
        "Return the list of modified or newly added code/SQL/config file paths (excluding .git/)."
    ),
    schema={"type": "array", "items": {"type": "string"}},
    role="Discover Changed Files",
    type_name="research",
    workspace="inherit",
)
log(f"Discovered {len(changed_files)} changed file(s)")

phase("Parallel Security & Quality Diff Review")
if changed_files:
    reviews = await parallel(
        changed_files,
        lambda f: agent(
            prompt=(
                f"Review `{f}` (and its git diff if tracked) for SQL injection, hardcoded secrets, "
                "sandbox/MCP compliance, and SentinelBI rule adherence. Reply with PASS or FAIL "
                "and concise line-referenced findings."
            ),
            schema={"type": "string"},
            role=f"Audit {f}",
            type_name="security-diff-reviewer",
            workspace="inherit",
        ),
    )
    for review in reviews:
        log(review)
else:
    log("No changed files detected for diff audit.")

phase("Eval & Control-Plane Verification")
eval_summary = await agent(
    prompt=(
        "Run `node .agents/skills/env-setup/scripts/verify-setup.mjs` and any project eval/test "
        "scripts present in the repository inside the sandbox. Report exact exit codes and metrics."
    ),
    schema={"type": "string"},
    role="Control-Plane & Eval Gate",
    type_name="eval-load-runner",
    workspace="share",
)
log(eval_summary)
