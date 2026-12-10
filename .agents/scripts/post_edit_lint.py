#!/usr/bin/env python3
"""SentinelBI Synchronous PostToolUse Auto-Linter & Formatter.

Runs local project formatters (Ruff, Prettier, sqlfluff, gofmt) on edited
workspace files without triggering remote downloads.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def _emit(obj: dict | None = None) -> None:
    sys.stdout.write(json.dumps(obj or {}) + "\n")
    sys.stdout.flush()
    raise SystemExit(0)


def _norm_compare(p: str | Path) -> str:
    resolved = str(Path(p).resolve())
    return resolved.lower() if os.name == "nt" else resolved


def _is_inside_dir(target_resolved: str, dir_path: str) -> bool:
    if not target_resolved or not dir_path:
        return False
    t = _norm_compare(target_resolved)
    d = _norm_compare(dir_path)
    sep = os.sep
    return t == d or t.startswith(d if d.endswith(sep) else f"{d}{sep}")


def _find_local_bin(
    roots: list[str], rel_candidates: list[str], fallback_cmd: str
) -> str | None:
    for root in roots:
        if not root:
            continue
        base = Path(root)
        for rel in rel_candidates:
            candidate = base / rel
            if candidate.exists():
                return str(candidate)
    return shutil.which(fallback_cmd)


def _run_formatter(bin_path: str | None, args: list[str], cwd: str) -> None:
    if not bin_path:
        return
    use_shell = os.name == "nt" and bin_path.lower().endswith((".cmd", ".bat"))
    cmd: str | list[str] = (
        subprocess.list2cmdline([bin_path, *args]) if use_shell else [bin_path, *args]
    )
    subprocess.run(
        cmd,
        cwd=cwd,
        shell=use_shell,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=8,
        check=False,
    )


def main() -> None:
    raw = sys.stdin.read()
    if not raw.strip():
        _emit({})

    try:
        payload = json.loads(raw)
    except Exception as exc:
        sys.stderr.write(f"post_edit_lint invalid stdin JSON: {exc}\n")
        _emit({})

    if payload.get("error"):
        _emit({})

    tool_call = payload.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    tool_lower = tool_name.lower()
    if (
        tool_name not in {"write_file", "edit_file", "write_to_file"}
        and "edit" not in tool_lower
        and "replace" not in tool_lower
    ):
        _emit({})

    args = tool_call.get("args") or {}
    if not isinstance(args, dict):
        _emit({})

    raw_path = (
        args.get("Path")
        or args.get("TargetFile")
        or args.get("target_file")
        or args.get("file_path")
        or args.get("path")
    )
    if not isinstance(raw_path, str) or not raw_path.strip():
        _emit({})

    cwd = str(payload.get("cwd") or os.getcwd())
    p = Path(raw_path)
    target_path = p.resolve() if p.is_absolute() else (Path(cwd) / p).resolve()
    if not target_path.exists() or not target_path.is_file():
        _emit({})

    target = str(target_path)
    workspace_paths = payload.get("workspacePaths")
    if not isinstance(workspace_paths, list):
        workspace_paths = []
    artifact_dir = str(payload.get("artifactDirectoryPath") or "")

    if artifact_dir and _is_inside_dir(target, artifact_dir):
        _emit({})
    if workspace_paths and not any(_is_inside_dir(target, w) for w in workspace_paths):
        _emit({})

    norm = target.replace("\\", "/").lower()
    if any(
        seg in norm
        for seg in ("/.git/", "/node_modules/", "/.venv/", "/dist/")
    ):
        _emit({})

    ext = target_path.suffix.lower()
    search_roots = [cwd, *workspace_paths]

    if ext in {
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
    }:
        prettier_bin = _find_local_bin(
            search_roots,
            [
                os.path.join("node_modules", ".bin", "prettier.cmd"),
                os.path.join("node_modules", ".bin", "prettier"),
                os.path.join("frontend", "node_modules", ".bin", "prettier.cmd"),
                os.path.join("frontend", "node_modules", ".bin", "prettier"),
            ],
            "prettier",
        )
        if prettier_bin:
            _run_formatter(
                prettier_bin, ["--write", "--log-level", "silent", target], cwd
            )
        elif ext == ".json":
            try:
                json.loads(target_path.read_text(encoding="utf-8"))
            except Exception as exc:
                sys.stderr.write(f"JSON syntax warning in {target}: {exc}\n")
    elif ext == ".py":
        ruff_bin = _find_local_bin(
            search_roots,
            [
                os.path.join(".venv", "Scripts", "ruff.exe"),
                os.path.join(".venv", "bin", "ruff"),
                os.path.join("backend", ".venv", "Scripts", "ruff.exe"),
                os.path.join("backend", ".venv", "bin", "ruff"),
            ],
            "ruff",
        )
        if ruff_bin:
            _run_formatter(ruff_bin, ["check", "--fix", "--quiet", target], cwd)
            _run_formatter(ruff_bin, ["format", "--quiet", target], cwd)
    elif ext == ".sql":
        sqlfluff_bin = _find_local_bin(
            search_roots,
            [
                os.path.join(".venv", "Scripts", "sqlfluff.exe"),
                os.path.join(".venv", "bin", "sqlfluff"),
                os.path.join("backend", ".venv", "Scripts", "sqlfluff.exe"),
                os.path.join("backend", ".venv", "bin", "sqlfluff"),
            ],
            "sqlfluff",
        )
        if sqlfluff_bin:
            _run_formatter(
                sqlfluff_bin, ["format", "--dialect", "postgres", target], cwd
            )
    elif ext == ".go":
        gofmt_bin = shutil.which("gofmt")
        if gofmt_bin:
            _run_formatter(gofmt_bin, ["-w", target], cwd)

    _emit({})


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        sys.stderr.write(f"post_edit_lint error: {exc}\n")
        _emit({})
