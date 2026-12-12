---
trigger: glob
globs: "frontend/**/*.ts, frontend/**/*.tsx"
description: "React 19 strict TypeScript, fetch-based SSE streaming via eventsource-parser, and Apache ECharts wrapper conventions."
---

# Frontend React 19 & Visualization Invariants

1. **Authenticated POST SSE Client**:
   - NEVER use native `window.EventSource` for `/api/v1/chat/stream`. Use `fetch()` with `POST`, `Authorization` / persona headers, `AbortController`, and `eventsource-parser` (`createParser`) over `response.body.getReader()`.
   - Gracefully ignore SSE comment lines (`: ping`) and handle mid-stream `error` events.
2. **Apache ECharts Integration**:
   - Build a clean, reusable `<EChartRenderer option={...} />` component directly over `echarts` using `useRef`, `useEffect`, and `ResizeObserver` (calling `chart.resize()` and `chart.dispose()` cleanly on unmount).
   - Do not install unmaintained legacy React chart wrappers.
3. **Type Safety**:
   - Keep `strict: true` in `tsconfig.json`. Define discriminated union TypeScript interfaces matching every backend SSE event (`stage_update`, `sql_diff`, `data_rows`, `chart_spec`, `token`, `audit_receipt`, `error`, `done`).
   - With project-referenced `tsconfig.json` (`"files": []`), NEVER use bare `tsc --noEmit` (it checks 0 files); configure `npm run typecheck` as `tsc --noEmit -p tsconfig.app.json && tsc --noEmit -p tsconfig.node.json` and retain `src/vite-env.d.ts` (`/// <reference types="vite/client" />`) for asset/CSS imports.
4. **UX Transparency**:
   - Every AI answer card MUST show collapsible inspectable tabs: Visualization/Table, Verified SQL & FinOps Savings Diff, Reasoning Trace, and Cryptographic Audit Hash Receipt.
