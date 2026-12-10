# Implementation Plan — <Milestone Name>

## 1. Objective & Scope
- **Goal**: <Concise problem statement and measurable outcome>
- **Out of Scope**: <Explicit boundaries>

## 2. Read-Only MCP Discovery Evidence
- **PostgreSQL (`postgres-sentinel-ro`)**: <Tables, schemas, row counts, constraints inspected>
- **Azure (`azure-readonly`)**: <Subscriptions/resources/monitoring context inspected>
- **Context7 (`context7-docs`)**: <Library versions and APIs verified>
- **GitHub (`github-readonly`)**: <Related issues, PRs, or branch context>

## 3. Proposed Architecture & File Changes
| Workstream | Target Files | Custom Agent / Workflow | Worktree Mode |
| --- | --- | --- | --- |
| Backend / SQL | `<paths>` | `sql-data-engineer` | `branch` |
| Frontend UI | `<paths>` | `frontend-ui-builder` | `branch` |
| Eval / Load | `<paths>` | `eval-load-runner` | `share` |

## 4. Verification & HITL Milestone Gates
- **Code Diff Review**: `security-diff-reviewer` audit + unit/integration test commands.
- **Eval/Load Log**: Dataset, baseline comparison, target p95 latency & accuracy threshold.
- **Browser QA Recording**: Routes, interactive flows, and console/network cleanliness checks.

## 5. Risks & Rollback Strategy
- <Migration expand-and-contract or feature-flag rollback steps>
