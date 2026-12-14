# SentinelBI — Antigravity Workspace Constitution

## Project Mission

SentinelBI is an AI-native, governed conversational BI and FinOps analytics platform built for enterprise retail analytics. Every feature aligns with Azure Well-Architected Framework (WAF) pillars: Reliability, Security, Cost Optimization, Operational Excellence, and Performance Efficiency.

SentinelBI operates across the **Antigravity App** (Mission Control / Agent Manager), **Antigravity IDE**, and **Antigravity CLI (`agy`)** around Antigravity's OS-level **Terminal Sandbox** (**Proceed in Sandbox** / `auto` mode). Every agent, subagent, and dynamic workflow in this repository MUST uphold these persistent invariants.

## 1. Mandatory 2026 Technology Stack (Strict Invariants)

- **Backend**: Python 3.12+, `uv` package manager, FastAPI >=0.135.0 using native `fastapi.sse` (`EventSourceResponse`, `ServerSentEvent`), Pydantic v2, SQLAlchemy 2.x async (`asyncpg`), LangGraph (`StateGraph` + `AsyncPostgresSaver`).
- **LLM & AI SDKs**: Microsoft Foundry unified SDK `azure-ai-projects>=2.0.0` (`AIProjectClient` + `.get_openai_client()`) and `langchain-openai` (`AzureChatOpenAI` with `method="json_schema", strict=True`). Support zero-cost local dev fallback via `LLM_PROVIDER=gemini` (Google AI Studio `gemini-3.5-flash`) or `LLM_PROVIDER=groq` (`openai/gpt-oss-120b`).
- **FORBIDDEN / RETIRED LIBRARIES**: NEVER install or import `azure-ai-inference` (retired Aug 2026), NEVER configure GitHub Models (retired Jul 2026), NEVER install `sqlglot[rs]` (deprecated; use `sqlglot[c]`), NEVER use `sse-starlette` where native `fastapi.sse` applies.
- **SQL & Lakehouse**: PostgreSQL 18 + pgvector (`HNSW`) + `tsvector` (`GIN`) + Reciprocal Rank Fusion (`k=60`); `sqlglot[c]` 30.x; DuckDB 2.0 LTS + PyIceberg (SQLite catalog default, optional MinIO + `iceberg-rest` profile).
- **Semantic Cache**: Redis 8 + `redisvl` (`AsyncSemanticCache` with mandatory RBAC `Tag` `filterable_fields`).
- **Frontend**: React 19, Vite, TypeScript (`strict: true`), Tailwind CSS, shadcn/ui, Apache ECharts (custom `ResizeObserver` wrapper), `eventsource-parser`, Zustand, TanStack Query.
- **Observability, Evals & Load Testing**: `azure-monitor-opentelemetry>=1.8.8`, `azure-ai-evaluation`, Locust headless CI.

## 2. Terminal Sandbox & Execution Boundaries

- **Operate inside the OS-level Terminal Sandbox**: Treat `Proceed in Sandbox` as the baseline execution boundary. Never attempt to circumvent sandbox limits, probe host credentials (`~/.ssh`, `~/.aws`, `~/.git-credentials`, `.env`), or alter Antigravity harness configuration.
- **No secret leakage**: Never commit, echo, or embed real credentials, API tokens, or connection strings containing passwords in source files, logs, artifacts, or `.agents/` configs. Use `.env` (gitignored) or host environment inheritance.
- **Respect lifecycle gates**: Every tool call passes through `.agents/hooks.json` (`PreToolUse` safety checks and `PostToolUse` formatters). If a hook denies or requests approval for an action, never work around the block—resolve the root safety issue or request explicit human authorization.

## 3. Lazy MCP & Read-Only External Context

- **Keep `.agents/mcp_config.json` tools lazy-loaded**: Never enable `"eager": true` globally; inspect cached schemas on demand via `call_mcp_tool` to preserve context budget.
- **PostgreSQL (`postgres-sentinel-ro`)**: Strictly read-only (`--access-mode=restricted`). Use bounded `LIMIT`s and `EXPLAIN` (without `ANALYZE` on expensive/untested plans) during exploration. Never run `INSERT`, `UPDATE`, `DELETE`, `DROP`, `TRUNCATE`, or `ALTER` against connected databases.
- **Azure (`azure-readonly`)**: Strictly read-only (`--read-only`). Inspect subscriptions, resource groups, Key Vault metadata, Azure Database for PostgreSQL, Storage, and Monitor telemetry without mutating live infrastructure.
- **Context7 (`context7-docs`)**: Verify current, version-specific APIs and library signatures before implementing framework, ORM, SQL, or UI integrations.
- **GitHub (`github-readonly`)**: Inspect issues, pull requests, diffs, and CI checks via read-only context before proposing repository changes.

## 4. Progressive Disclosure & Modular Control Plane

- **Rules (`.agents/rules/*.md`)**: Flat one-level Markdown files only, each starting with valid snake_case YAML frontmatter (`trigger: always_on | model_decision | glob | manual`) and capped at 24 KB. Keep `always_on` rules lean to preserve the 20,000-token rules budget.
- **Skills (`.agents/skills/<name>/SKILL.md`)**: On-demand procedural playbooks whose `name` matches the lowercase kebab-case folder name; offload templates and scripts into `resources/` and `scripts/`.
- **Subagents & `/run-workflow`**: Delegate specialized workstreams to `.agents/agents/*.md` and parallel/staged fan-outs to `/run-workflow` (`.agents/workflows/*.py`). Always isolate concurrent file-editing agents in dedicated Git worktrees (`workspace: "branch"` or `"share"`), never colliding on the primary working tree.

## 5. Engineering Discipline, TDD & Verifiable HITL Artifacts

- **Strict TDD for critical layers**: For security, SQL rewriting, RLS, and audit modules, follow: define Pydantic/interface contracts -> write failing `pytest` tests -> implement minimal passing code -> refactor.
- **Async-first backend**: Keep backend fully async; never introduce blocking I/O (`time.sleep`, sync `requests`, sync DB drivers) inside FastAPI route handlers or LangGraph async nodes.
- **Post-milestone quality gate**: After every milestone, verify zero lint errors (`ruff check`), zero type errors (`mypy` / `tsc --noEmit`), and green `pytest` suites.
- **Verifiable Human-in-the-Loop (HITL) Milestone Artifacts**:
  1. **Implementation Plans**: Scoped architecture, files impacted, MCP verification evidence, worktree split, and rollback plan—submitted for review before broad or multi-file edits.
  2. **Code Diffs**: Clean, formatted, linted, and security-reviewed diffs with passing unit/integration checks.
  3. **Eval/Load Logs**: Reproducible benchmark outputs covering NL-to-SQL / BI accuracy, p50/p95/p99 latency, throughput, and error rates—never claim performance or accuracy without log evidence.
  4. **Browser QA Recordings**: End-to-end visual verification, console/network error checks, and interactive walkthrough recordings captured via the `browser` subagent for all UI/dashboard milestones.
