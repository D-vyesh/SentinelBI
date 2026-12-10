#!/usr/bin/env node
/**
 * SentinelBI Control-Plane Verification Script
 * Audits all six Antigravity workspace primitives without leaking secret values.
 */

import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";

const ROOT = process.cwd();
const AGENTS_DIR = path.join(ROOT, ".agents");

const VALID_RULE_TRIGGERS = new Set([
  "always_on",
  "model_decision",
  "glob",
  "manual",
]);

const KNOWN_TOOLS = new Set([
  "read_file",
  "write_file",
  "edit_file",
  "run_command",
  "manage_task",
  "schedule",
  "search_web",
  "call_mcp_tool",
  "list_resources",
  "read_resource",
  "invoke_subagent",
  "define_subagent",
  "manage_subagents",
  "send_message",
  "ask_question",
  "run_workflow",
  "update_focus",
  "update_steps",
  "search_marketplace",
  "list_plugin_accounts",
  "swarm",
]);

let errors = 0;
let warnings = 0;

function pass(msg) {
  console.log(`[PASS] ${msg}`);
}

function warn(msg) {
  warnings += 1;
  console.log(`[WARN] ${msg}`);
}

function fail(msg) {
  errors += 1;
  console.error(`[FAIL] ${msg}`);
}

function parseFrontmatter(content) {
  const match = content.match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/);
  if (!match) return null;
  const raw = match[1];
  const data = {};
  const lines = raw.split(/\r?\n/);
  let currentListKey = null;
  let blockKey = null;
  let blockLines = [];

  const flushBlock = () => {
    if (blockKey) {
      data[blockKey] = blockLines.join(" ").trim();
      blockKey = null;
      blockLines = [];
    }
  };

  for (const line of lines) {
    if (blockKey) {
      if (/^\s{2,}/.test(line) || line.trim() === "") {
        blockLines.push(line.trim());
        continue;
      }
      flushBlock();
    }

    const listMatch = line.match(/^\s*-\s+(.+)$/);
    if (listMatch && currentListKey) {
      data[currentListKey].push(
        listMatch[1].trim().replace(/^["']|["']$/g, ""),
      );
      continue;
    }

    currentListKey = null;
    const kv = line.match(/^([A-Za-z0-9_]+):\s*(.*)$/);
    if (!kv) continue;
    const [, key, valRaw] = kv;
    const val = valRaw.trim();
    if (val === "" || val === "[]") {
      data[key] = [];
      currentListKey = key;
    } else if (val === ">-" || val === ">" || val === "|" || val === "|-") {
      blockKey = key;
      blockLines = [];
    } else {
      data[key] = val.replace(/^["']|["']$/g, "");
    }
  }
  flushBlock();
  return data;
}

function checkCmd(cmd, args = ["--version"]) {
  const res = spawnSync(cmd, args, {
    encoding: "utf8",
    shell: process.platform === "win32",
    timeout: 15000,
  });
  return res.status === 0;
}

console.log(`=== SentinelBI Control-Plane Verification (${ROOT}) ===`);

// 1. Root AGENTS.md
const agentsMdPath = path.join(ROOT, "AGENTS.md");
if (!fs.existsSync(agentsMdPath)) {
  fail("Missing root AGENTS.md");
} else {
  const content = fs.readFileSync(agentsMdPath, "utf8");
  const bytes = Buffer.byteLength(content, "utf8");
  if (/^---\r?\n/.test(content)) {
    fail("AGENTS.md must NOT have YAML frontmatter");
  } else if (bytes > 24000) {
    fail(`AGENTS.md exceeds 24,000 bytes (${bytes} bytes)`);
  } else {
    pass(`AGENTS.md valid (${bytes} bytes, no frontmatter)`);
  }
}

// 2. Flat .agents/rules/*.md
const rulesDir = path.join(AGENTS_DIR, "rules");
if (!fs.existsSync(rulesDir)) {
  fail("Missing .agents/rules directory");
} else {
  const entries = fs.readdirSync(rulesDir, { withFileTypes: true });
  const nestedDirs = entries.filter((e) => e.isDirectory());
  if (nestedDirs.length > 0) {
    fail(
      `Nested directories inside .agents/rules/ are ignored without rules.json: ${nestedDirs.map((d) => d.name).join(", ")}`,
    );
  }
  const mdFiles = entries.filter((e) => e.isFile() && e.name.endsWith(".md"));
  if (mdFiles.length === 0) {
    fail("No rule files found in .agents/rules/");
  }
  let alwaysOnBytes = 0;
  for (const file of mdFiles) {
    const full = path.join(rulesDir, file.name);
    const content = fs.readFileSync(full, "utf8");
    const bytes = Buffer.byteLength(content, "utf8");
    if (bytes > 24000) {
      fail(`Rule ${file.name} exceeds 24,000 bytes (${bytes} bytes)`);
      continue;
    }
    const fm = parseFrontmatter(content);
    if (!fm || !VALID_RULE_TRIGGERS.has(fm.trigger)) {
      fail(`Rule ${file.name} missing valid frontmatter trigger`);
      continue;
    }
    if (fm.trigger === "model_decision" && !fm.description) {
      fail(`Rule ${file.name} (model_decision) missing description`);
      continue;
    }
    if (fm.trigger === "glob") {
      const globs = fm.globs || fm.glob || "";
      if (!globs) {
        fail(`Rule ${file.name} (glob) missing globs`);
        continue;
      }
      if (String(globs).includes("//*")) {
        fail(`Rule ${file.name} has malformed glob '//*' (use '/**/*')`);
        continue;
      }
    }
    if (fm.trigger === "always_on") {
      alwaysOnBytes += bytes;
    }
    pass(`Rule ${file.name} (trigger=${fm.trigger}, ${bytes} bytes)`);
  }
  pass(`Aggregate always_on rules size: ${alwaysOnBytes} bytes`);
}

// 3. .agents/mcp_config.json
const mcpPath = path.join(AGENTS_DIR, "mcp_config.json");
if (!fs.existsSync(mcpPath)) {
  fail("Missing .agents/mcp_config.json");
} else {
  try {
    const mcp = JSON.parse(fs.readFileSync(mcpPath, "utf8"));
    const servers = mcp.mcpServers || {};
    const expected = [
      "postgres-sentinel-ro",
      "azure-readonly",
      "context7-docs",
      "github-readonly",
    ];
    for (const name of expected) {
      if (!servers[name]) {
        fail(`Missing MCP server '${name}' in .agents/mcp_config.json`);
      } else {
        const cfg = servers[name];
        const raw = JSON.stringify(cfg);
        if (/\$\{[A-Za-z0-9_]+\}/.test(raw)) {
          fail(`MCP '${name}' contains unsupported \${VAR} interpolation`);
        }
        const envVals = Object.values(cfg.env || {});
        if (envVals.some((v) => v === "")) {
          fail(`MCP '${name}' has empty string env override (clears host env)`);
        }
        const hasEager = Object.values(cfg.tools || {}).some(
          (t) => t && t.eager === true,
        );
        if (hasEager) {
          warn(`MCP '${name}' marks tool(s) eager=true; prefer lazy loading`);
        } else {
          pass(`MCP '${name}' configured lazily`);
        }
      }
    }
  } catch (err) {
    fail(`Invalid JSON in .agents/mcp_config.json: ${err.message}`);
  }
}

// 4. .agents/skills/<name>/SKILL.md
const skillsDir = path.join(AGENTS_DIR, "skills");
if (!fs.existsSync(skillsDir)) {
  fail("Missing .agents/skills directory");
} else {
  const dirs = fs
    .readdirSync(skillsDir, { withFileTypes: true })
    .filter((d) => d.isDirectory());
  if (dirs.length === 0) fail("No skill directories found in .agents/skills/");
  for (const d of dirs) {
    const skillMd = path.join(skillsDir, d.name, "SKILL.md");
    if (!fs.existsSync(skillMd)) {
      fail(`Skill '${d.name}' missing SKILL.md`);
      continue;
    }
    const fm = parseFrontmatter(fs.readFileSync(skillMd, "utf8"));
    if (!/^[a-z0-9-]+$/.test(d.name)) {
      fail(`Skill folder '${d.name}' must be lowercase kebab-case`);
    } else if (!fm || !fm.name || !fm.description) {
      fail(`Skill '${d.name}' missing valid YAML frontmatter name or description`);
    } else if (fm.name !== d.name) {
      fail(`Skill '${d.name}' frontmatter name '${fm.name}' mismatches folder`);
    } else {
      pass(`Skill '${d.name}' valid`);
    }
  }
}

// 5. .agents/agents/*.md & .agents/workflows/*.py
const customAgentsDir = path.join(AGENTS_DIR, "agents");
if (!fs.existsSync(customAgentsDir)) {
  fail("Missing .agents/agents directory");
} else {
  const files = fs
    .readdirSync(customAgentsDir, { withFileTypes: true })
    .filter((e) => e.isFile() && e.name.endsWith(".md"));
  if (files.length === 0) fail("No custom agent definitions in .agents/agents/");
  for (const f of files) {
    const fm = parseFrontmatter(
      fs.readFileSync(path.join(customAgentsDir, f.name), "utf8"),
    );
    if (!fm || !fm.name || !fm.description) {
      fail(`Agent '${f.name}' missing required name or description`);
      continue;
    }
    const tools = Array.isArray(fm.tools) ? fm.tools : [];
    const unknown = tools.filter((t) => !KNOWN_TOOLS.has(t));
    if (unknown.length > 0) {
      fail(`Agent '${f.name}' declares unknown tools: ${unknown.join(", ")}`);
    } else {
      pass(`Agent '${fm.name}' valid (${tools.length} tools)`);
    }
  }
}

const workflowsDir = path.join(AGENTS_DIR, "workflows");
if (!fs.existsSync(workflowsDir)) {
  warn("Missing .agents/workflows directory for reusable /run-workflow scripts");
} else {
  const pyFiles = fs
    .readdirSync(workflowsDir)
    .filter((f) => f.endsWith(".py"));
  if (pyFiles.length === 0) {
    warn("No reusable .py workflow scripts in .agents/workflows/");
  } else {
    pass(`Workflow scripts present: ${pyFiles.join(", ")}`);
  }
}

// 6. .agents/hooks.json
const hooksPath = path.join(AGENTS_DIR, "hooks.json");
if (!fs.existsSync(hooksPath)) {
  fail("Missing .agents/hooks.json");
} else {
  try {
    const hooks = JSON.parse(fs.readFileSync(hooksPath, "utf8"));
    let hasPre = false;
    let hasPost = false;
    for (const [hookName, spec] of Object.entries(hooks)) {
      if (Array.isArray(spec.PreToolUse)) hasPre = true;
      if (Array.isArray(spec.PostToolUse)) hasPost = true;
      for (const ev of ["PreToolUse", "PostToolUse"]) {
        for (const group of spec[ev] || []) {
          for (const h of group.hooks || []) {
            const cmd = h.command || "";
            if (/\.(?:agents)[/\\]/.test(cmd)) {
              fail(
                `Hook '${hookName}' (${ev}) uses '.agents/' prefix inside command '${cmd}' (hook CWD is already .agents/)`,
              );
            }
            const m = cmd.match(/\.(?:\/|\\)(hooks|scripts)(?:\/|\\)([^\s"']+)/);
            if (m) {
              const target = path.join(AGENTS_DIR, m[1], m[2]);
              if (!fs.existsSync(target)) {
                fail(
                  `Hook '${hookName}' (${ev}) references missing script ${m[1]}/${m[2]}`,
                );
              }
            }
          }
        }
      }
    }
    if (!hasPre) fail(".agents/hooks.json missing PreToolUse handlers");
    if (!hasPost) fail(".agents/hooks.json missing PostToolUse handlers");
    if (hasPre && hasPost) pass(".agents/hooks.json valid (PreToolUse + PostToolUse)");
  } catch (err) {
    fail(`Invalid JSON in .agents/hooks.json: ${err.message}`);
  }
}

// 7. .gitignore check
const gitignorePath = path.join(ROOT, ".gitignore");
if (fs.existsSync(gitignorePath)) {
  const giLines = fs
    .readFileSync(gitignorePath, "utf8")
    .split(/\r?\n/)
    .map((l) => l.trim());
  if (giLines.some((l) => l === ".agents" || l === ".agents/" || l === "*agents*")) {
    warn(".gitignore excludes '.agents'/'*agents*'; isolated branch worktrees only inherit tracked files");
  } else {
    pass(".gitignore does not exclude .agents/");
  }
}

// 8. Environment & Toolchain Readiness
for (const tool of ["node", "npx", "uv", "uvx", "git", "python"]) {
  if (checkCmd(tool)) {
    pass(`Toolchain available: ${tool}`);
  } else {
    warn(`Toolchain missing on PATH: ${tool}`);
  }
}
for (const [optTool, optArgs] of [
  ["docker", ["--version"]],
  ["az", ["version"]],
  ["azd", ["version"]],
]) {
  if (checkCmd(optTool, optArgs)) {
    pass(`Cloud/Container CLI available: ${optTool}`);
  } else {
    warn(`Cloud/Container CLI missing on PATH: ${optTool}`);
  }
}

if (process.env.DATABASE_URI) {
  pass("DATABASE_URI environment variable is set (value redacted)");
} else {
  warn("DATABASE_URI not set in host env (needed by postgres-sentinel-ro MCP)");
}

const gitHead = spawnSync("git", ["rev-parse", "--verify", "HEAD"], {
  cwd: ROOT,
  encoding: "utf8",
});
if (gitHead.status === 0) {
  pass(`Git HEAD initialized (${gitHead.stdout.trim().slice(0, 7)})`);
} else {
  warn(
    "Git repository has no commits yet; make an initial commit before using workspace='branch' worktrees",
  );
}

console.log(
  `\nSummary: ${errors} error(s), ${warnings} warning(s).`,
);
process.exit(errors > 0 ? 1 : 0);
