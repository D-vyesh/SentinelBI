"""
SentinelBI Parallel Worktree Feature Workflow (/run-workflow)

Usage in Antigravity App or CLI (`agy`):
  /run-workflow Run .agents/workflows/parallel_worktree_feature.py to implement <feature>

Optional Args:
  {"feature": "...", "run_evals": true}
"""

feature = args.get("feature", "Implement the requested SentinelBI milestone task")
run_evals = args.get("run_evals", True)

phase("Plan & Decompose Worktrees")
plan = await agent(
    prompt=(
        f"Analyze the SentinelBI repository and plan this task: {feature}. "
        "Decompose into disjoint backend/SQL tasks (for sql-data-engineer) and "
        "frontend UI tasks (for frontend-ui-builder). If one side has no work, "
        "return an empty string for that task."
    ),
    schema={
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "sql_task": {"type": "string"},
            "ui_task": {"type": "string"},
            "eval_scope": {"type": "string"},
        },
        "required": ["summary", "sql_task", "ui_task", "eval_scope"],
    },
    role="BI Architect",
    type_name="bi-architect",
    workspace="inherit",
)
log("Plan:", plan["summary"])

phase("Parallel Worktree Implementation")
work_items = []
if plan["sql_task"].strip():
    work_items.append(("sql-data-engineer", "SQL/Backend Worktree", plan["sql_task"]))
if plan["ui_task"].strip():
    work_items.append(("frontend-ui-builder", "Frontend UI Worktree", plan["ui_task"]))

impl_results = []
if work_items:
    impl_results = await parallel(
        work_items,
        lambda item: agent(
            prompt=(
                f"{item[2]}\n\n"
                "Operate in your isolated Git worktree, run unit/build checks after your final edit, "
                "and return branch name, changed files, and exact observed test results."
            ),
            schema={"type": "string"},
            role=item[1],
            type_name=item[0],
            workspace="branch",
        ),
    )
    for res in impl_results:
        log(res)
else:
    log("No implementation tasks generated.")

phase("Security Diff & Eval Audit")
audit_tasks = [
    (
        "security-diff-reviewer",
        "Security Diff Audit",
        f"Audit implementation outputs for security, SQL injection, secret hygiene, and rule compliance:\n{impl_results}",
        "inherit",
    )
]
if run_evals and plan["eval_scope"].strip():
    audit_tasks.append(
        (
            "eval-load-runner",
            "Eval & Load Runner",
            f"Run available eval/load/test checks for scope: {plan['eval_scope']}. Report exact observed metrics.",
            "share",
        )
    )

audit_results = await parallel(
    audit_tasks,
    lambda item: agent(
        prompt=item[2],
        schema={"type": "string"},
        role=item[1],
        type_name=item[0],
        workspace=item[3],
    ),
)
for res in audit_results:
    log(res)
