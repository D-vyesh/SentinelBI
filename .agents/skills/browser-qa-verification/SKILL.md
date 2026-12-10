---
name: browser-qa-verification
description: >-
  Verifies SentinelBI web dashboards and interactive UI flows against a running
  local server using the browser subagent to capture Browser QA Recordings. Use
  after frontend edits or before UI milestone sign-off. Don't use for backend-only
  SQL or CLI tasks (use eval-and-load-harness instead).
---

# SentinelBI Browser QA Verification Playbook

Follow this playbook to produce verifiable **Browser QA Recordings** and console/network checks for frontend milestones.

## Steps

1. **Start Local Server as Daemon**:
   - Launch the SentinelBI frontend/API server with `run_command` (`IsDaemon: true`, `WaitMsBeforeAsync: 500`), noting the exact `http://localhost:<PORT>` URL.
   - Do **not** probe or scrape the page with `curl` or `python` to substitute for browser QA.
2. **Delegate Live Verification to `browser` Subagent**:
   - Invoke the built-in `browser` subagent via `invoke_subagent` (`TypeName: "browser"`, `Role: "Frontend Browser QA"`) with explicit scenarios from [browser-qa-checklist.md](./resources/browser-qa-checklist.md).
   - Specify exact completion conditions: navigation, interactive chart/filter/query flows, desktop + mobile viewport checks, console error check, and network 4xx/5xx check.
   - Wait without polling (`stop calling tools` or continue unrelated work until notified).
3. **Resolve Issues & Re-Verify**:
   - If the `browser` subagent reports visual bugs, uncaught console errors, or failed API calls, fix them, re-run checks, and re-verify in the same `browser` conversation via `send_message`.
4. **Stop Daemon & Deliver Artifact**:
   - Cleanly terminate the background dev server via `manage_task` (`Action: "kill"`) once QA completes.
   - Present the **Browser QA Recording** / screenshots and pass/fail matrix for Human-in-the-Loop approval.
