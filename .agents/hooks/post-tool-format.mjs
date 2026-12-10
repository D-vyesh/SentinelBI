#!/usr/bin/env node
/**
 * SentinelBI Synchronous PostToolUse Auto-Formatter
 * Runs local project formatters (Prettier, Ruff, sqlfluff, gofmt) on edited
 * workspace files without triggering remote package downloads.
 */

import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";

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

function out(obj = {}) {
  process.stdout.write(`${JSON.stringify(obj)}\n`);
  process.exit(0);
}

function normalizeForCompare(p) {
  const resolved = path.resolve(p);
  return process.platform === "win32" ? resolved.toLowerCase() : resolved;
}

function isInsideDir(targetResolved, dirPath) {
  if (!targetResolved || !dirPath) return false;
  const t = normalizeForCompare(targetResolved);
  const d = normalizeForCompare(dirPath);
  return t === d || t.startsWith(d.endsWith(path.sep) ? d : `${d}${path.sep}`);
}

function findLocalBin(roots, relCandidates, fallbackCmd) {
  for (const root of roots) {
    if (!root) continue;
    for (const rel of relCandidates) {
      const full = path.join(root, rel);
      if (fs.existsSync(full)) return full;
    }
  }
  const probe = spawnSync(
    process.platform === "win32" ? "where" : "which",
    [fallbackCmd],
    { encoding: "utf8", timeout: 2000 },
  );
  if (probe.status === 0 && probe.stdout.trim()) {
    return probe.stdout.trim().split(/\r?\n/)[0].trim();
  }
  return null;
}

function runFormatter(bin, args, cwd) {
  if (!bin) return;
  spawnSync(bin, args, {
    cwd,
    encoding: "utf8",
    shell: process.platform === "win32" && /\.(cmd|bat)$/i.test(bin),
    timeout: 6000,
    stdio: ["ignore", "ignore", "pipe"],
  });
}

async function main() {
  const raw = await readStdin();
  if (!raw.trim()) out({});

  let payload;
  try {
    payload = JSON.parse(raw);
  } catch (err) {
    process.stderr.write(`post-tool-format invalid stdin JSON: ${err.message}\n`);
    out({});
  }

  if (payload.error) out({});

  const toolCall = payload.toolCall || {};
  const toolName = String(toolCall.name || "");
  if (toolName !== "write_file" && toolName !== "edit_file") out({});

  const rawPath = toolCall.args?.Path;
  if (!rawPath || typeof rawPath !== "string") out({});

  const cwd = payload.cwd || process.cwd();
  const target = path.isAbsolute(rawPath)
    ? path.resolve(rawPath)
    : path.resolve(cwd, rawPath);

  if (!fs.existsSync(target) || !fs.statSync(target).isFile()) out({});

  const workspacePaths = Array.isArray(payload.workspacePaths)
    ? payload.workspacePaths
    : [];
  const artifactDir = payload.artifactDirectoryPath || "";

  if (artifactDir && isInsideDir(target, artifactDir)) out({});
  if (
    workspacePaths.length > 0 &&
    !workspacePaths.some((w) => isInsideDir(target, w))
  ) {
    out({});
  }

  const norm = target.replace(/\\/g, "/").toLowerCase();
  if (
    norm.includes("/.git/") ||
    norm.includes("/node_modules/") ||
    norm.includes("/.venv/") ||
    norm.includes("/dist/")
  ) {
    out({});
  }

  const ext = path.extname(target).toLowerCase();
  const searchRoots = [cwd, ...workspacePaths];

  if (
    [
      ".ts",
      ".tsx",
      ".js",
      ".jsx",
      ".mjs",
      ".cjs",
      ".css",
      ".scss",
      ".html",
      ".json",
      ".yaml",
      ".yml",
    ].includes(ext)
  ) {
    const prettierBin = findLocalBin(
      searchRoots,
      [
        path.join("node_modules", ".bin", "prettier.cmd"),
        path.join("node_modules", ".bin", "prettier"),
      ],
      "prettier",
    );
    if (prettierBin) {
      runFormatter(prettierBin, ["--write", "--log-level", "silent", target], cwd);
    } else if (ext === ".json") {
      try {
        JSON.parse(fs.readFileSync(target, "utf8"));
      } catch (err) {
        process.stderr.write(`JSON syntax warning in ${target}: ${err.message}\n`);
      }
    }
  } else if (ext === ".py") {
    const ruffBin = findLocalBin(
      searchRoots,
      [
        path.join(".venv", "Scripts", "ruff.exe"),
        path.join(".venv", "bin", "ruff"),
      ],
      "ruff",
    );
    if (ruffBin) {
      runFormatter(ruffBin, ["check", "--fix", "--quiet", target], cwd);
      runFormatter(ruffBin, ["format", "--quiet", target], cwd);
    }
  } else if (ext === ".sql") {
    const sqlfluffBin = findLocalBin(
      searchRoots,
      [
        path.join(".venv", "Scripts", "sqlfluff.exe"),
        path.join(".venv", "bin", "sqlfluff"),
      ],
      "sqlfluff",
    );
    if (sqlfluffBin) {
      runFormatter(sqlfluffBin, ["format", "--dialect", "postgres", target], cwd);
    }
  } else if (ext === ".go") {
    const gofmtBin = findLocalBin([], [], "gofmt");
    if (gofmtBin) {
      runFormatter(gofmtBin, ["-w", target], cwd);
    }
  }

  out({});
}

main().catch((err) => {
  process.stderr.write(`post-tool-format error: ${err.message}\n`);
  out({});
});
