---
name: bootstrap-sentinelbi
description: >-
  Scaffolds the SentinelBI monorepo directory layout, pyproject.toml (uv),
  React 19 Vite app, docker-compose.yml (Postgres 18 + pgvector, Redis 8),
  .env.example, and GitHub Actions CI. Use once at project initialization.
---

# Bootstrap SentinelBI Monorepo

## Goal

Transform an initialized `SentinelBI` folder into a clean, runnable full-stack workspace adhering strictly to [`AGENTS.md`](../../../AGENTS.md).

## Steps

1. Create directories:
   - `backend/app/{api,core,agents,governance,finops,semantic,lakehouse,audit,db}`
   - `backend/tests/{unit,integration,security,evals,load}`
   - `frontend/`
   - `semantic/{models,metrics}`
   - `infra/modules`
   - `.github/workflows`
2. Initialize `backend/pyproject.toml` using `uv` for Python 3.12+ with pinned modern dependencies:
   - Runtime: `fastapi>=0.135.0`, `uvicorn[standard]`, `pydantic-settings`, `sqlalchemy[asyncio]`, `asyncpg`, `psycopg[binary,pool]`, `alembic`, `pgvector`, `sqlglot[c]`, `langgraph`, `langgraph-checkpoint-postgres`, `langchain-openai`, `azure-ai-projects>=2.0.0`, `azure-identity`, `azure-monitor-opentelemetry>=1.8.8`, `redisvl`, `duckdb>=2.0.0`, `pyiceberg[sql-sqlite,pyarrow,pyiceberg-core]>=0.9.0`, `numpy`.
   - Dev extras: `pytest`, `pytest-asyncio`, `httpx`, `ruff`, `mypy`, `locust`, `azure-ai-evaluation`.
   - Never install retired/deprecated packages (`azure-ai-inference`, `sqlglot[rs]`, or `sse-starlette` for native SSE endpoints).
3. Create `docker-compose.yml` defining `postgres` (`pgvector/pgvector:pg18` mounted at `/var/lib/postgresql`—NOT `/var/lib/postgresql/data`—on `127.0.0.1:5432`) and `redis` (`redis:8-alpine` on `127.0.0.1:6379`) with `CHANGE_ME` defaults and healthchecks, plus optional `lakehouse` profile (`minio` + `tabulario/iceberg-rest`).
4. Scaffold `frontend/` with Vite + React 19 + TypeScript (`strict: true`, `src/vite-env.d.ts`, and `"typecheck": "tsc --noEmit -p tsconfig.app.json && tsc --noEmit -p tsconfig.node.json"`) + Tailwind CSS v4 (`@tailwindcss/vite`) + `echarts` + `eventsource-parser` + `lucide-react` + `zustand` + `@tanstack/react-query`.
5. Keep [`.env.example`](../../../.env.example) (never commit `.env`) and [`.gitignore`](../../../.gitignore) covering `.env`, `__pycache__/`, `.venv/`, `node_modules/`, `lakehouse/*.db`, and `dist/`.
6. Verify `docker compose config`, `uv lock`, `npm run typecheck`, `npm run lint`, and `npm run build` succeed cleanly.
