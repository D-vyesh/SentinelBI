#!/usr/bin/env node
/**
 * SentinelBI Synchronous PreToolUse Safety Gate
 * Enforces Terminal Sandbox boundaries, secret hygiene, and read-only MCP invariants.
 */

import fs from "node:fs";
import path from "node:path";

function readStdin() {
  return new Promise((resolve) => {
    let data = "";
    process.stdin.setEncoding("utf8");
    process.stdin.on("data", (chunk) => {
      data += chunk;
    });
    process.stdin.on("end", () => resolve(data));
    process.stdin.on("error", () => resolve(data));
  });
}

function out(obj) {
  process.stdout.write(`${JSON.stringify(obj)}\n`);
  process.exit(0);
}

function normalizeForCompare(p) {
  const resolved = path.resolve(p);
  return process.platform === "win32" ? resolved.toLowerCase() : resolved;
}

function resolveTarget(targetPath, cwd) {
  if (!targetPath) return "";
  return path.isAbsolute(targetPath)
    ? path.resolve(targetPath)
    : path.resolve(cwd || process.cwd(), targetPath);
}

function isInsideDir(targetResolved, dirPath) {
  if (!targetResolved || !dirPath) return false;
  const t = normalizeForCompare(targetResolved);
  const d = normalizeForCompare(dirPath);
  return t === d || t.startsWith(d.endsWith(path.sep) ? d : `${d}${path.sep}`);
}

function isSensitiveEnvFile(resolvedPath) {
  const base = path.basename(resolvedPath).toLowerCase();
  if (
    base === ".env.example" ||
    base === ".env.template" ||
    base === ".env.sample"
  ) {
    return false;
  }
  return base === ".env" || base.startsWith(".env.");
}

function isProtectedPath(resolvedPath) {
  if (!resolvedPath) return false;
  const norm = resolvedPath.replace(/\\/g, "/").toLowerCase();
  const base = path.basename(norm);
  if (isSensitiveEnvFile(resolvedPath)) return true;
  if (
    base === "id_rsa" ||
    base === "id_ed25519" ||
    base.endsWith(".pem") ||
    base.endsWith(".key") ||
    base.endsWith(".pfx") ||
    base.endsWith(".p12")
  ) {
    return true;
  }
  if (
    norm.includes("/.ssh/") ||
    norm.includes("/.aws/") ||
    norm.includes("/.gnupg/") ||
    norm.endsWith("/.git-credentials") ||
    norm.endsWith("/.git/config") ||
    norm.includes("/.git/hooks/")
  ) {
    return true;
  }
  return false;
}

function containsLiveSecret(text, resolvedPath) {
  if (!text) return false;
  const norm = (resolvedPath || "").replace(/\\/g, "/").toLowerCase();
  // Skip scanning the safety hook itself or template examples marked with placeholders.
  if (norm.includes("/.agents/hooks/") || norm.endsWith("/.env.example")) {
    return false;
  }

  const secretPatterns = [
    /\bAKIA[0-9A-Z]{16}\b/,
    /\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b/,
    /-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----/,
    /\bsk-(?:live|proj|ant)-[A-Za-z0-9_-]{20,}\b/,
    /postgres(?:ql)?:\/\/[^:\s]+:(?!CHANGE_ME|YOUR_|<password>|example)[^@\s]{6,}@[^\s/]*(?:database\.azure\.com|rds\.amazonaws\.com|neon\.tech|supabase\.co)/i,
  ];
  return secretPatterns.some((re) => re.test(text));
}

function checkFileWrite(args, cwd, workspacePaths, artifactDir, targetResolved) {
  if (!targetResolved) return null;

  if (isProtectedPath(targetResolved)) {
    return {
      decision: "deny",
      reason:
        "Blocked by SentinelBI PreToolUse safety gate: modifying .env, private keys, credentials, or .git internals is prohibited.",
    };
  }

  const allowedRoots = [...(workspacePaths || []), artifactDir].filter(Boolean);
  if (
    allowedRoots.length > 0 &&
    !allowedRoots.some((root) => isInsideDir(targetResolved, root))
  ) {
    return {
      decision: "force_ask",
      reason:
        "SentinelBI PreToolUse safety gate: target path is outside workspace and artifact directories; explicit human approval required.",
    };
  }

  const parts = [];
  if (typeof args.Content === "string") parts.push(args.Content);
  if (typeof args.Replacement === "string") parts.push(args.Replacement);
  if (Array.isArray(args.Edits)) {
    for (const e of args.Edits) {
      if (e && typeof e.Replacement === "string") parts.push(e.Replacement);
    }
  }
  const combined = parts.join("\n");
  if (containsLiveSecret(combined, targetResolved)) {
    return {
      decision: "deny",
      reason:
        "Blocked by SentinelBI PreToolUse safety gate: potential secret, token, or private key detected in file edit.",
    };
  }
  return null;
}

function checkCommand(args) {
  if (args.BypassSandbox === true) {
    return {
      decision: "force_ask",
      reason:
        "SentinelBI PreToolUse safety gate: BypassSandbox=true escapes the OS-level Terminal Sandbox and requires explicit human confirmation.",
    };
  }

  const cmd = String(args.CommandLine || "").trim();
  if (!cmd) return null;

  const hardDenyPatterns = [
    {
      re: /(?:^|[;&|\s])rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(?:\/(?:\s|$)|~|\/\*|\$HOME|\.\.)/i,
      msg: "destructive recursive deletion outside safe scope",
    },
    {
      re: /Remove-Item\b[^\r\n]*-Recurse[^\r\n]*(?:[A-Za-z]:\\|\/\s|\$env:USERPROFILE)/i,
      msg: "destructive PowerShell recursive deletion on root or user profile",
    },
    {
      re: /(?:^|[;&|\s])(?:format\s+[a-zA-Z]:|mkfs\.)/i,
      msg: "disk formatting command",
    },
    {
      re: /(?:curl|wget)\b[^|\r\n]*\|\s*(?:sh|bash|zsh|pwsh|powershell)\b/i,
      msg: "remote download piped directly to shell",
    },
    {
      re: /(?:iwr|Invoke-WebRequest|irm|Invoke-RestMethod)\b[^|\r\n]*\|\s*(?:iex|Invoke-Expression)\b/i,
      msg: "remote download piped directly to Invoke-Expression",
    },
    {
      re: /(?:^|[;&|\s])(?:sudo|runas)\b/i,
      msg: "privilege escalation command",
    },
    {
      re: /\bgit\s+push\b[^\r\n]*(?:--force(?!-with-lease)|-f\b)/i,
      msg: "destructive git force-push",
    },
    {
      re: /(?:cat|type|Get-Content|head|tail|more|less|Select-String|rg|grep)\s+[^\r\n]*(?:\.ssh[/\\]|\.aws[/\\]credentials|\.git-credentials|(?<![.\w-])\.env(?:\.local|\.prod|\.production)?(?![.\w-]))/i,
      msg: "shell command reading sensitive credential file",
    },
    {
      re: /\bDROP\s+DATABASE\b/i,
      msg: "destructive DROP DATABASE statement",
    },
    {
      re: /\bTRUNCATE\b[^\r\n]*\baudit\.query_ledger\b/i,
      msg: "prohibited TRUNCATE targeting audit.query_ledger",
    },
    {
      re: /\bSET\s+app\.allowed_regions\b/i,
      msg: "session-level SET app.allowed_regions is prohibited; use transactional SET LOCAL / set_config(..., true)",
    },
    {
      re: /\b(?:az\s+(?:group|postgres|sql|keyvault|storage|aks|webapp)\s+[^\r\n]*\bdelete\b|terraform\s+destroy\b)/i,
      msg: "destructive cloud infrastructure deletion",
    },
    {
      re: /\bpsql\b[^\r\n]*\b(?:DROP\s+(?:TABLE|SCHEMA|DATABASE)|TRUNCATE\s+TABLE)\b/i,
      msg: "destructive SQL statement via psql CLI",
    },
  ];

  for (const { re, msg } of hardDenyPatterns) {
    if (re.test(cmd)) {
      return {
        decision: "deny",
        reason: `Blocked by SentinelBI PreToolUse safety gate: ${msg}.`,
      };
    }
  }

  const askPatterns = [
    {
      re: /\bgit\s+(?:push|reset\s+--hard|clean\s+-[a-zA-Z]*f)\b/i,
      msg: "git history/remote state mutation requires explicit approval",
    },
    {
      re: /\b(?:npm|pnpm|yarn|uv|twine)\s+publish\b/i,
      msg: "package publishing requires explicit approval",
    },
  ];

  for (const { re, msg } of askPatterns) {
    if (re.test(cmd)) {
      return {
        decision: "force_ask",
        reason: `SentinelBI PreToolUse safety gate: ${msg}.`,
      };
    }
  }

  return null;
}

function checkMcp(toolName, args) {
  let serverName = "";
  let mcpTool = "";
  let argString = "";

  if (toolName === "call_mcp_tool") {
    serverName = String(args.ServerName || "").toLowerCase();
    mcpTool = String(args.ToolName || "").toLowerCase();
    argString = JSON.stringify(args.Arguments || {});
  } else if (toolName.startsWith("mcp_")) {
    const lower = toolName.toLowerCase();
    serverName = lower;
    mcpTool = lower;
    argString = JSON.stringify(args || {});
  } else {
    return null;
  }

  if (serverName.includes("postgres")) {
    const sqlWriteRe =
      /\b(?:INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|DROP\s+(?:TABLE|VIEW|SCHEMA|DATABASE|INDEX|FUNCTION)|TRUNCATE\s+|ALTER\s+(?:TABLE|SCHEMA|DATABASE|ROLE)|CREATE\s+(?:TABLE|VIEW|SCHEMA|INDEX|FUNCTION|ROLE)|GRANT\s+|REVOKE\s+|COPY\s+.*\s+(?:FROM|TO)|BEGIN\s+READ\s+WRITE|SET\s+app\.allowed_regions)\b|\bset_config\s*\(/i;
    const multiStmtEscapeRe = /;\s*(?:COMMIT|ROLLBACK|BEGIN|INSERT|UPDATE|DELETE|DROP|TRUNCATE|ALTER|CREATE)\b/i;
    if (sqlWriteRe.test(argString) || multiStmtEscapeRe.test(argString)) {
      return {
        decision: "deny",
        reason:
          "Blocked by SentinelBI PreToolUse safety gate: postgres-readonly permits strictly read-only SELECT/EXPLAIN queries without multi-statement escapes.",
      };
    }
  }

  if (serverName.includes("azure") || serverName.includes("github")) {
    const mutatingToolRe =
      /(?:^|_)(?:create|update|delete|remove|merge|push|put|patch|fork|approve|dismiss|close|reopen|assign|trigger|run_workflow|dispatch|write)(?:_|$)/i;
    if (mutatingToolRe.test(mcpTool)) {
      return {
        decision: "deny",
        reason: `Blocked by SentinelBI PreToolUse safety gate: mutating tool '${mcpTool}' is disallowed on read-only MCP bridge '${serverName}'.`,
      };
    }
  }

  return null;
}

async function main() {
  const raw = await readStdin();
  if (!raw.trim()) out({ decision: "allow" });

  let payload;
  try {
    payload = JSON.parse(raw);
  } catch (err) {
    process.stderr.write(`pre-tool-safety invalid stdin JSON: ${err.message}\n`);
    out({ decision: "allow" });
  }

  const toolCall = payload.toolCall || {};
  const toolName = String(toolCall.name || "");
  const args = toolCall.args || {};
  const cwd = payload.cwd || process.cwd();
  const workspacePaths = Array.isArray(payload.workspacePaths)
    ? payload.workspacePaths
    : [];
  const artifactDir = payload.artifactDirectoryPath || "";

  if (toolName === "read_file") {
    const targetResolved = resolveTarget(args.Path, cwd);
    if (targetResolved && isProtectedPath(targetResolved)) {
      out({
        decision: "deny",
        reason:
          "Blocked by SentinelBI PreToolUse safety gate: reading .env or sensitive key/credential files is prohibited.",
      });
    }
  }

  if (toolName === "write_file" || toolName === "edit_file") {
    const targetResolved = resolveTarget(args.Path, cwd);
    const verdict = checkFileWrite(
      args,
      cwd,
      workspacePaths,
      artifactDir,
      targetResolved,
    );
    if (verdict) out(verdict);
  }

  if (toolName === "run_command") {
    const verdict = checkCommand(args);
    if (verdict) out(verdict);
  }

  if (toolName === "call_mcp_tool" || toolName.startsWith("mcp_")) {
    const verdict = checkMcp(toolName, args);
    if (verdict) out(verdict);
  }

  out({ decision: "allow" });
}

main().catch((err) => {
  process.stderr.write(`pre-tool-safety error: ${err.message}\n`);
  out({ decision: "allow" });
});
