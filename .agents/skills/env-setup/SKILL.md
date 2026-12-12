---
name: env-setup
description: >-
  Validates and bootstraps SentinelBI's Antigravity .agents/ control plane,
  Terminal Sandbox readiness, runtime toolchains, and read-only MCP auth.
  Use when onboarding a new workstation, troubleshooting hooks/MCPs/worktrees,
  or verifying workspace configuration. Don't use for feature implementation
  or SQL exploration (use plan-milestone or postgres-bi-exploration instead).
---

# SentinelBI Environment & Control-Plane Setup

Use this playbook to verify that Antigravity App, Antigravity IDE, and Antigravity CLI (`agy`) can operate safely around the Terminal Sandbox and all six `.agents/` primitives.

## Steps

1. **Run the automated control-plane diagnostic**:
   Execute [verify-setup.mjs](./scripts/verify-setup.mjs) from the repository root:
   ```bash
   node .agents/skills/env-setup/scripts/verify-setup.mjs
   ```
   Confirm exit code `0` and check any `[WARN]` items for missing workstation auth or initial Git commit readiness.

2. **Verify Terminal Sandbox (`Proceed in Sandbox`)**:
   - **Antigravity App / IDE**: Set project permission preset to **Request Review** or **Auto** (or **Sandbox Mode** + **Proceed in Sandbox**).
   - **Antigravity CLI (`agy`)**: Launch with `agy --sandbox` or `agy --mode=auto` (or configure `~/.gemini/antigravity-cli/settings.json` with `"enableTerminalSandbox": true` and `"toolPermission": "proceed-in-sandbox"`).

3. **Verify initial Git commit for isolated worktrees**:
   - `invoke_subagent` and `/run-workflow` with `workspace: "branch"` require at least one commit on `main`.
   - If `git rev-parse --verify HEAD` fails, instruct the user to review and commit the initial repository files before launching parallel branch worktrees.

4. **Verify Read-Only MCP Authentication (never commit secrets)**:
   - **`postgres-sentinel-ro`**: Export `DATABASE_URI` in the host shell (modeled on `.env.example`) using a dedicated PostgreSQL role (`sentinel_reader`) with `default_transaction_read_only = on`.
   - **`azure-readonly`**: Sign in locally via `az login` or `azd auth login` (Microsoft Entra ID RBAC).
   - **`context7-docs` & `github-readonly`**: In Antigravity App (**Customizations > Installed > MCP Servers**) or `agy` (`/mcp`), verify `context7-docs` connects cleanly and complete OAuth authentication for `github-readonly`.

5. **Refresh CLI / App Discovery**:
   - In `agy`, run `/skills reload`, `/hooks`, `/agents`, and `/mcp` to confirm all primitives loaded cleanly.
6. **Subagent & Browser QA Prerequisites**:
   - **Custom Subagents (`.agents/agents/*.md`)**: Enable MCP access via `inheritMcp: true` in frontmatter—NEVER list `call_mcp_tool`, `list_resources`, or `read_resource` under `tools:` (executor construction rejects them).
   - **Browser Subagent QA**: Before running UI verification (`browser-qa-verification`), ensure Google Chrome has remote debugging enabled at `chrome://inspect/#remote-debugging` (so `DevToolsActivePort` exists).
