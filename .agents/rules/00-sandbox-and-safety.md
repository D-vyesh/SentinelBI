---
trigger: always_on
description: "OS-level Terminal Sandbox, credential hygiene, and PreToolUse safety invariants across Antigravity App, IDE, and CLI."
---

# Sandbox & Safety Invariants

1. **Terminal Sandbox First**: Run build, lint, test, and eval commands inside the OS-level Terminal Sandbox (`Proceed in Sandbox` / `auto` mode). Only request unsandboxed execution (`BypassSandbox`) when a legitimate task requires host-level network or service access (such as starting a local DB tunnel or running `az login`), and always wait for explicit user approval.
2. **Zero Credential Exposure**:
   - Never read, write, print, or commit `.env`, `*.pem`, `*.key`, `~/.ssh/*`, `~/.aws/*`, or `~/.git-credentials`.
   - Never embed passwords, tokens, or live connection strings in code, tests, `.agents/` files, or artifacts; reference `.env.example` placeholders (`CHANGE_ME`) only.
3. **Read-Only External Boundaries**:
   - External MCP connections (`postgres-sentinel-ro`, `azure-readonly`, `github-readonly`) are strictly read-only. Never attempt multi-statement SQL escapes (`COMMIT;`, `BEGIN READ WRITE`), DDL/DML mutations, or unapproved infrastructure changes.
4. **Hook Integrity**:
   - Never modify `.agents/hooks.json` or `.agents/scripts/*` to silence a `PreToolUse` safety denial during normal feature work. If blocked, surface the exact `reason` to the user.
