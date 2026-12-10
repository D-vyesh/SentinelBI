---
trigger: glob
globs: "*.tsx, *.ts, *.jsx, *.js, *.css, *.html, **/*.tsx, **/*.ts"
description: "Frontend UI standards, Context7 verification, accessibility, and mandatory Browser QA Recording verification."
---

# Frontend & Browser QA Rules

1. **Library Verification via Context7**:
   - Before integrating charting, table, state, or UI component libraries, consult `context7-docs` MCP for current version APIs so deprecated props or patterns are avoided.
2. **Reliability & Accessibility**:
   - Handle loading, empty, error, and large-dataset states explicitly in all BI visualizations and query results views.
   - Maintain keyboard navigation, semantic landmarks, accessible labels, and responsive desktop + mobile layouts.
3. **Zero Console/Network Errors & Browser QA Gate**:
   - Every UI change MUST be verified against a running local server using the `browser` subagent following `.agents/skills/browser-qa-verification/SKILL.md`.
   - Do not claim UI readiness without a Browser QA Recording / screenshot evidence confirming zero uncaught console errors, zero failed API requests, and verified interactive flows.
