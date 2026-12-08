"""The tools the agent can call, plus their JSON schemas for the Messages API.

Every file path is resolved against the repository root and rejected if it
escapes it (``../``, absolute paths, symlinks pointing outside).
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .sandbox import CommandResult, Runner, truncate

IGNORED_DIRS = {".git", "node_modules", "venv", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache",
                ".ruff_cache", "dist", "build", ".tox", ".eggs"}
MAX_FILE_BYTES = 400_000


class ToolError(Exception):
    """Raised for bad tool input; the message is sent back to the model."""


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "list_files",
        "description": "List files in the repository (recursively), optionally filtered by a glob such as '*.py' or 'src/**'.",
        "input_schema": {
            "type": "object",
            "properties": {
                "glob": {"type": "string", "description": "Optional glob filter, matched against the relative path."},
            },
        },
    },
    {
        "name": "read_file",
        "description": "Read a text file. Returns numbered lines. Use start_line/end_line (1-based, inclusive) for large files.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "search_code",
        "description": "Search the repository with a Python regular expression. Returns matching lines as path:line: text.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "glob": {"type": "string", "description": "Optional glob to restrict which files are searched, e.g. '*.py'."},
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "edit_file",
        "description": (
            "Replace an exact snippet in a file. old_str must appear exactly once in the file "
            "(include surrounding lines to make it unique). Prefer this over write_file for existing files."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_str": {"type": "string"},
                "new_str": {"type": "string"},
            },
            "required": ["path", "old_str", "new_str"],
        },
    },
    {
        "name": "write_file",
        "description": "Create a new file or fully overwrite an existing one with the given content.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
    {
        "name": "run_command",
        "description": (
            "Run ONE command in the repository root inside the sandbox (no pipes/redirects). "
            "Allowed programs include pytest, python, grep, find, git (read-only sub-commands). "
            "Use it to reproduce the bug and to run the test suite."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout": {"type": "integer", "description": "Seconds, default 120, max 600."},
            },
            "required": ["command"],
        },
    },
    {
        "name": "finish",
        "description": (
            "Call when the fix is complete and the tests pass. Provide a PR title and a markdown PR body "
            "explaining the root cause, the fix, and how it was tested."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "summary": {"type": "string", "description": "Markdown PR body."},
            },
            "required": ["title", "summary"],
        },
    },
]


@dataclass
class Workspace:
    root: Path
    runner: Runner
    test_command: str = "pytest -q"
    changed_files: set[str] = field(default_factory=set)
    command_log: list[CommandResult] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.root = Path(self.root).resolve()

    # ---------- path safety ----------
    def resolve(self, rel: str) -> Path:
        if not rel or rel.strip() == "":
            raise ToolError("path is required")
        while rel.startswith("./"):
            rel = rel[2:]
        p = (Path(rel) if rel.startswith("/") else self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"path '{rel}' is outside the repository")
        if any(part == ".git" for part in p.relative_to(self.root).parts):
            raise ToolError("the .git directory is off limits")
        return p

    def rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def iter_files(self, glob: str | None = None):
        for p in sorted(self.root.rglob("*")):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(self.root).parts
            if any(part in IGNORED_DIRS or part.endswith(".egg-info") for part in rel_parts):
                continue
            rel = "/".join(rel_parts)
            if glob and not (fnmatch.fnmatch(rel, glob) or fnmatch.fnmatch(p.name, glob)):
                continue
            yield p, rel

    # ---------- tools ----------
    def list_files(self, glob: str | None = None) -> str:
        files = [rel for _, rel in self.iter_files(glob)]
        if not files:
            return "(no files match)"
        if len(files) > 500:
            return "\n".join(files[:500]) + f"\n... and {len(files) - 500} more (use a glob to narrow down)"
        return "\n".join(files)

    def read_file(self, path: str, start_line: int | None = None, end_line: int | None = None) -> str:
        p = self.resolve(path)
        if not p.is_file():
            raise ToolError(f"file not found: {path}")
        if p.stat().st_size > MAX_FILE_BYTES:
            raise ToolError(f"{path} is too large; read it in ranges with start_line/end_line")
        try:
            lines = p.read_text().splitlines()
        except UnicodeDecodeError:
            raise ToolError(f"{path} is not a text file")
        start = max(1, start_line or 1)
        end = min(len(lines), end_line or len(lines))
        width = len(str(end))
        body = "\n".join(f"{i:>{width}} | {lines[i - 1]}" for i in range(start, end + 1))
        return truncate(f"{path} (lines {start}-{end} of {len(lines)})\n{body}")

    def search_code(self, pattern: str, glob: str | None = None) -> str:
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise ToolError(f"invalid regex: {e}")
        hits: list[str] = []
        for p, rel in self.iter_files(glob):
            try:
                text = p.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            for n, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{rel}:{n}: {line.strip()[:200]}")
                    if len(hits) >= 200:
                        return "\n".join(hits) + "\n... (stopped after 200 matches)"
        return "\n".join(hits) if hits else "(no matches)"

    def edit_file(self, path: str, old_str: str, new_str: str) -> str:
        p = self.resolve(path)
        if not p.is_file():
            raise ToolError(f"file not found: {path} (use write_file to create it)")
        text = p.read_text()
        count = text.count(old_str)
        if count == 0:
            raise ToolError("old_str was not found. Re-read the file and copy the snippet exactly, including whitespace.")
        if count > 1:
            raise ToolError(f"old_str appears {count} times; include more surrounding lines so it is unique.")
        p.write_text(text.replace(old_str, new_str, 1))
        self.changed_files.add(self.rel(p))
        return f"Edited {path}."

    def write_file(self, path: str, content: str) -> str:
        p = self.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        self.changed_files.add(self.rel(p))
        return f"Wrote {len(content.splitlines())} lines to {path}."

    def run_command(self, command: str, timeout: int | None = None) -> str:
        t = min(max(int(timeout or 120), 1), 600)
        res = self.runner.run(command, self.root, timeout=t)
        self.command_log.append(res)
        return res.render()

    def run_tests(self) -> CommandResult:
        res = self.runner.run(self.test_command, self.root, timeout=600)
        self.command_log.append(res)
        return res

    # ---------- dispatch ----------
    def call(self, name: str, args: dict[str, Any]) -> str:
        handlers = {
            "list_files": self.list_files,
            "read_file": self.read_file,
            "search_code": self.search_code,
            "edit_file": self.edit_file,
            "write_file": self.write_file,
            "run_command": self.run_command,
        }
        if name not in handlers:
            raise ToolError(f"unknown tool '{name}'")
        try:
            return handlers[name](**args)
        except TypeError as e:
            raise ToolError(f"bad arguments for {name}: {e}")
