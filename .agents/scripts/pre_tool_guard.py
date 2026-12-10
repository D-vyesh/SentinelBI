#!/usr/bin/env python3
"""SentinelBI Synchronous PreToolUse Safety Gate.

Enforces Terminal Sandbox boundaries, secret hygiene, SQL/audit invariants,
and read-only MCP boundaries across Antigravity App, IDE, and CLI.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()
    raise SystemExit(0)


def _norm_compare(p: str | Path) -> str:
    resolved = str(Path(p).resolve())
    return resolved.lower() if os.name == "nt" else resolved


def _resolve_target(target_path: str | None, cwd: str | None) -> str:
    if not target_path:
        return ""
    p = Path(target_path)
    if p.is_absolute():
        return str(p.resolve())
    base = Path(cwd) if cwd else Path.cwd()
    return str((base / p).resolve())


def _is_inside_dir(target_resolved: str, dir_path: str) -> bool:
    if not target_resolved or not dir_path:
        return False
    t = _norm_compare(target_resolved)
    d = _norm_compare(dir_path)
    sep = os.sep
    return t == d or t.startswith(d if d.endswith(sep) else f"{d}{sep}")


def _extract_target_arg(args: dict[str, Any]) -> str:
    for key in ("Path", "TargetFile", "target_file", "file_path", "path"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def _is_sensitive_env_file(resolved_path: str) -> bool:
    base = Path(resolved_path).name.lower()
    if base in {".env.example", ".env.template", ".env.sample"}:
        return False
    return base == ".env" or base.startswith(".env.")


def _is_protected_path(resolved_path: str) -> bool:
    if not resolved_path:
        return False
    norm = resolved_path.replace("\\", "/").lower()
    base = Path(norm).name
    if _is_sensitive_env_file(resolved_path):
        return True
    if base in {"id_rsa", "id_ed25519"} or base.endswith((".pem", ".key", ".pfx", ".p12")):
        return True
    if (
        "/.ssh/" in norm
        or "/.aws/" in norm
        or "/.gnupg/" in norm
        or norm.endswith("/.git-credentials")
        or norm.endswith("/.git/config")
        or "/.git/hooks/" in norm
    ):
        return True
    return False


_SECRET_PATTERNS = [
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----"),
    re.compile(r"\bsk-(?:live|proj|ant)-[A-Za-z0-9_-]{20,}\b"),
    re.compile(
        r"postgres(?:ql)?://[^:\s]+:(?!CHANGE_ME|YOUR_|<password>|example)[^@\s]{6,}@"
        r"[^\s/]*(?:database\.azure\.com|rds\.amazonaws\.com|neon\.tech|supabase\.co)",
        re.IGNORECASE,
    ),
]


def _contains_live_secret(text: str, resolved_path: str) -> bool:
    if not text:
        return False
    norm = (resolved_path or "").replace("\\", "/").lower()
    if (
        "/.agents/hooks/" in norm
        or "/.agents/scripts/" in norm
        or norm.endswith("/.env.example")
    ):
        return False
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


def _check_file_write(
    args: dict[str, Any],
    workspace_paths: list[str],
    artifact_dir: str,
    target_resolved: str,
) -> dict[str, Any] | None:
    if not target_resolved:
        return None

    if _is_protected_path(target_resolved):
        return {
            "decision": "deny",
            "reason": (
                "Blocked by SentinelBI PreToolUse guardrail: modifying .env, private keys, "
                "credentials, or .git internals is prohibited."
            ),
        }

    allowed_roots = [p for p in [*workspace_paths, artifact_dir] if p]
    if allowed_roots and not any(_is_inside_dir(target_resolved, root) for root in allowed_roots):
        return {
            "decision": "force_ask",
            "reason": (
                "SentinelBI PreToolUse guardrail: target path is outside workspace and artifact "
                "directories; explicit human approval required."
            ),
        }

    parts: list[str] = []
    for key in ("Content", "Replacement"):
        val = args.get(key)
        if isinstance(val, str):
            parts.append(val)
    edits = args.get("Edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict) and isinstance(item.get("Replacement"), str):
                parts.append(item["Replacement"])

    if _contains_live_secret("\n".join(parts), target_resolved):
        return {
            "decision": "deny",
            "reason": (
                "Blocked by SentinelBI PreToolUse guardrail: potential live secret, token, or "
                "private key detected in file edit."
            ),
        }
    return None


_HARD_DENY_CMD_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?:^|[;&|\s])rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(?:/(?:\s|$)|~|/\*|\$HOME|\.\.)",
            re.IGNORECASE,
        ),
        "destructive recursive deletion outside safe scope",
    ),
    (
        re.compile(
            r"Remove-Item\b[^\r\n]*-Recurse[^\r\n]*(?:[A-Za-z]:\\|/\s|\$env:USERPROFILE)",
            re.IGNORECASE,
        ),
        "destructive PowerShell recursive deletion on root or user profile",
    ),
    (
        re.compile(r"(?:^|[;&|\s])(?:format\s+[a-zA-Z]:|mkfs\.)", re.IGNORECASE),
        "disk formatting command",
    ),
    (
        re.compile(
            r"(?:curl|wget)\b[^|\r\n]*\|\s*(?:sh|bash|zsh|pwsh|powershell)\b",
            re.IGNORECASE,
        ),
        "remote download piped directly to shell",
    ),
    (
        re.compile(
            r"(?:iwr|Invoke-WebRequest|irm|Invoke-RestMethod)\b[^|\r\n]*\|\s*(?:iex|Invoke-Expression)\b",
            re.IGNORECASE,
        ),
        "remote download piped directly to Invoke-Expression",
    ),
    (
        re.compile(r"(?:^|[;&|\s])(?:sudo|runas)\b", re.IGNORECASE),
        "privilege escalation command",
    ),
    (
        re.compile(r"\bgit\s+push\b[^\r\n]*(?:--force(?!-with-lease)|-f\b)", re.IGNORECASE),
        "destructive git force-push",
    ),
    (
        re.compile(
            r"(?:cat|type|Get-Content|head|tail|more|less|Select-String|rg|grep)\s+[^\r\n]*"
            r"(?:\.ssh[/\\]|\.aws[/\\]credentials|\.git-credentials|(?<![.\w-])\.env(?:\.local|\.prod|\.production)?(?![.\w-]))",
            re.IGNORECASE,
        ),
        "shell command reading sensitive credential file",
    ),
    (
        re.compile(r"\bDROP\s+DATABASE\b", re.IGNORECASE),
        "destructive DROP DATABASE statement",
    ),
    (
        re.compile(r"\bTRUNCATE\b[^\r\n]*\baudit\.query_ledger\b", re.IGNORECASE),
        "prohibited TRUNCATE targeting audit.query_ledger",
    ),
    (
        re.compile(r"\bSET\s+app\.allowed_regions\b", re.IGNORECASE),
        "session-level SET app.allowed_regions is prohibited; use transactional SET LOCAL / set_config(..., true)",
    ),
    (
        re.compile(
            r"\b(?:az\s+(?:group|postgres|sql|keyvault|storage|aks|webapp)\s+[^\r\n]*\bdelete\b|terraform\s+destroy\b)",
            re.IGNORECASE,
        ),
        "destructive cloud infrastructure deletion",
    ),
    (
        re.compile(
            r"\bpsql\b[^\r\n]*\b(?:DROP\s+(?:TABLE|SCHEMA|DATABASE)|TRUNCATE\s+TABLE)\b",
            re.IGNORECASE,
        ),
        "destructive SQL statement via psql CLI",
    ),
]

_ASK_CMD_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"\bgit\s+(?:push|reset\s+--hard|clean\s+-[a-zA-Z]*f)\b", re.IGNORECASE),
        "git history/remote state mutation requires explicit approval",
    ),
    (
        re.compile(r"\b(?:npm|pnpm|yarn|uv|twine)\s+publish\b", re.IGNORECASE),
        "package publishing requires explicit approval",
    ),
]


def _check_command(args: dict[str, Any]) -> dict[str, Any] | None:
    if args.get("BypassSandbox") is True:
        return {
            "decision": "force_ask",
            "reason": (
                "SentinelBI PreToolUse guardrail: BypassSandbox=true escapes the OS-level Terminal "
                "Sandbox and requires explicit human confirmation."
            ),
        }

    cmd = str(args.get("CommandLine") or args.get("command") or "").strip()
    if not cmd:
        return None

    for pattern, msg in _HARD_DENY_CMD_PATTERNS:
        if pattern.search(cmd):
            return {
                "decision": "deny",
                "reason": f"Blocked by SentinelBI PreToolUse guardrail: {msg}.",
            }

    for pattern, msg in _ASK_CMD_PATTERNS:
        if pattern.search(cmd):
            return {
                "decision": "force_ask",
                "reason": f"SentinelBI PreToolUse guardrail: {msg}.",
            }

    return None


_PG_SQL_WRITE_RE = re.compile(
    r"\b(?:INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|"
    r"DROP\s+(?:TABLE|VIEW|SCHEMA|DATABASE|INDEX|FUNCTION)|TRUNCATE\s+|"
    r"ALTER\s+(?:TABLE|SCHEMA|DATABASE|ROLE)|CREATE\s+(?:TABLE|VIEW|SCHEMA|INDEX|FUNCTION|ROLE)|"
    r"GRANT\s+|REVOKE\s+|COPY\s+.*\s+(?:FROM|TO)|BEGIN\s+READ\s+WRITE|"
    r"SET\s+app\.allowed_regions)\b|\bset_config\s*\(",
    re.IGNORECASE,
)
_PG_MULTI_STMT_RE = re.compile(
    r";\s*(?:COMMIT|ROLLBACK|BEGIN|INSERT|UPDATE|DELETE|DROP|TRUNCATE|ALTER|CREATE)\b",
    re.IGNORECASE,
)
_MUTATING_MCP_TOOL_RE = re.compile(
    r"(?:^|_)(?:create|update|delete|remove|merge|push|put|patch|fork|approve|dismiss|"
    r"close|reopen|assign|trigger|run_workflow|dispatch|write)(?:_|$)",
    re.IGNORECASE,
)


def _check_mcp(tool_name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    if tool_name == "call_mcp_tool":
        server_name = str(args.get("ServerName") or "").lower()
        mcp_tool = str(args.get("ToolName") or "").lower()
        arg_string = json.dumps(args.get("Arguments") or {})
    elif tool_name.startswith("mcp_"):
        lower = tool_name.lower()
        server_name = lower
        mcp_tool = lower
        arg_string = json.dumps(args or {})
    else:
        return None

    if "postgres" in server_name:
        if _PG_SQL_WRITE_RE.search(arg_string) or _PG_MULTI_STMT_RE.search(arg_string):
            return {
                "decision": "deny",
                "reason": (
                    "Blocked by SentinelBI PreToolUse guardrail: postgres-sentinel-ro permits "
                    "strictly read-only SELECT/EXPLAIN queries without multi-statement escapes."
                ),
            }

    if "azure" in server_name or "github" in server_name:
        if _MUTATING_MCP_TOOL_RE.search(mcp_tool):
            return {
                "decision": "deny",
                "reason": (
                    f"Blocked by SentinelBI PreToolUse guardrail: mutating tool '{mcp_tool}' "
                    f"is disallowed on read-only MCP bridge '{server_name}'."
                ),
            }

    return None


def main() -> None:
    raw = sys.stdin.read()
    if not raw.strip():
        _emit({"decision": "allow"})

    try:
        payload = json.loads(raw)
    except Exception as exc:
        sys.stderr.write(f"pre_tool_guard invalid stdin JSON: {exc}\n")
        _emit({"decision": "allow"})

    tool_call = payload.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    args = tool_call.get("args") or {}
    if not isinstance(args, dict):
        args = {}

    cwd = str(payload.get("cwd") or os.getcwd())
    workspace_paths = payload.get("workspacePaths")
    if not isinstance(workspace_paths, list):
        workspace_paths = []
    artifact_dir = str(payload.get("artifactDirectoryPath") or "")

    if tool_name == "read_file":
        target_resolved = _resolve_target(_extract_target_arg(args), cwd)
        if target_resolved and _is_protected_path(target_resolved):
            _emit({
                "decision": "deny",
                "reason": (
                    "Blocked direct access to .env or sensitive key/credential file. "
                    "Inspect .env.example instead."
                ),
            })

    if (
        tool_name in {"write_file", "edit_file", "write_to_file"}
        or "edit" in tool_name.lower()
        or "replace" in tool_name.lower()
    ):
        target_resolved = _resolve_target(_extract_target_arg(args), cwd)
        verdict = _check_file_write(args, workspace_paths, artifact_dir, target_resolved)
        if verdict:
            _emit(verdict)

    if tool_name == "run_command":
        verdict = _check_command(args)
        if verdict:
            _emit(verdict)

    if tool_name == "call_mcp_tool" or tool_name.startswith("mcp_"):
        verdict = _check_mcp(tool_name, args)
        if verdict:
            _emit(verdict)

    _emit({"decision": "allow"})


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        sys.stderr.write(f"pre_tool_guard error: {exc}\n")
        _emit({"decision": "allow"})
