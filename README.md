# SentinelBI — Antigravity Control Plane & Engineering Blueprint

SentinelBI is an AI-native, governed conversational BI and FinOps analytics platform built around Google Antigravity (**Antigravity App**, **Antigravity IDE**, and **Antigravity CLI (`agy`)**) and its OS-level **Terminal Sandbox** (**Proceed in Sandbox** / `auto` mode).

## Six Workspace Primitives

1. **Root Constitution ([`AGENTS.md`](./AGENTS.md))**: Persistent workspace invariants locking the 2026 technology stack (Python 3.12+, FastAPI >=0.135.0 `fastapi.sse`, LangGraph, `azure-ai-projects>=2.0.0`, PostgreSQL 18 + pgvector, `sqlglot[c]` 30.x, DuckDB 2.0 + PyIceberg, Redis 8 + `redisvl`, React 19 + Apache ECharts), sandbox boundaries, TDD discipline, and HITL artifacts.
2. **Flat Modular Rules (`.agents/rules/*.md`)**: Single-level rules covering sandbox safety (`00-*`), HITL milestones (`01-*`), read-only SQL/migrations (`02-*`), Azure cloud security (`03-*`), BI eval/load hygiene (`04-*`), frontend & browser QA (`05-*`), worktree hygiene (`06-*`), release checklist (`99-*`), plus domain invariants (`python-backend.md`, `postgres-rls-audit.md`, `sqlglot-governance.md`, `frontend-react-echarts.md`).
3. **Lazy Read-Only MCP Bridges (`.agents/mcp_config.json`)**: Lazy-loaded tool schemas bridging:
   - `postgres-sentinel-ro` (`uvx postgres-mcp --access-mode=restricted`, inherits `DATABASE_URI` from host environment)
   - `azure-readonly` (`npx -y @azure/mcp@latest server start --read-only`, uses `az login` / Entra ID)
   - `context7-docs` (`npx -y @upstash/context7-mcp@latest`)
   - `github-readonly` (`https://api.githubcopilot.com/mcp/readonly`, read-only Streamable HTTP)
4. **Progressive Skills (`.agents/skills/<name>/SKILL.md`)**:
   - Control-plane & verification: `env-setup`, `plan-milestone`, `postgres-bi-exploration`, `eval-and-load-harness`, `browser-qa-verification`, `parallel-worktree-delivery`
   - Application lifecycle: `bootstrap-sentinelbi`, `seed-retail-warehouse`, `verify-rls-and-audit`, `run-nl2sql-eval`, `run-loadfast-ci`
5. **Custom Subagents & Dynamic Workflows (`.agents/agents/*.md`, `.agents/workflows/*.py`)**: Specialist agents (`bi-architect`, `sql-data-engineer`, `finops-sql-optimizer`, `frontend-ui-builder`, `frontend-viz-builder`, `qa-browser-verifier`, `eval-load-runner`, `security-diff-reviewer`, `security-rls-auditor`) plus `/run-workflow` parallel worktree scripts.
6. **Lifecycle Hooks (`.agents/hooks.json`)**: Synchronous Python `PreToolUse` safety checks (`.agents/scripts/pre_tool_guard.py`) and `PostToolUse` auto-linter/formatters (`.agents/scripts/post_edit_lint.py`, supporting Ruff `check --fix` + `format`, Prettier, `sqlfluff`, JSON check, and `gofmt`).

## Quick Start

1. **Initial Git commit (required before Git worktrees)**: Ensure `main` has an initial commit before invoking parallel `workspace: "branch"` subagents or `/run-workflow` worktree pipelines.
2. **Enable Terminal Sandbox & Permissions**:
   - **Antigravity App / IDE**: Enable **Sandbox Mode** + **Proceed in Sandbox** (or `agy --mode=auto` / `Shift + Tab` in CLI).
   - Configure `/permissions` for Docker/Azure/test allowlists, asklists, and denylists, and configure per-port Browser Actuation Rules for `localhost:5173` and `localhost:8000`.
3. **Authenticate Read-Only MCPs**:
   - Export `DATABASE_URI` in the host shell (modeled on `.env.example`) pointing to `sentinel_reader`.
   - Run `az login` for `azure-readonly`, and configure/authenticate `context7-docs` and `github-readonly` via `/mcp` or Antigravity Customizations.
4. **Verify Control Plane**:
   ```bash
   node .agents/skills/env-setup/scripts/verify-setup.mjs
   ```
5. **Bootstrap Monorepo**:
   Invoke the `bootstrap-sentinelbi` skill (or `/bootstrap-sentinelbi`) once ready to scaffold `backend/`, `frontend/`, `docker-compose.yml`, `semantic/`, `infra/`, and `.github/workflows/`.
