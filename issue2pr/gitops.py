"""Thin, injection-safe wrappers around git and the GitHub CLI.

All commands use argument lists (never ``shell=True``), so issue titles or
branch names can't inject shell commands.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class GitError(RuntimeError):
    pass


def _run(argv: list[str], cwd: Path | None = None, check: bool = True) -> str:
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise GitError(f"{' '.join(argv[:3])} ... failed ({p.returncode}): {p.stderr.strip()[:800]}")
    return p.stdout


def git(cwd: Path, *args: str, check: bool = True) -> str:
    return _run(["git", "-c", "core.quotepath=off", *args], cwd=cwd, check=check)


def ensure_repo(root: Path) -> None:
    """Make ``root`` a git repo with a baseline commit so we can diff the agent's changes."""
    if not (root / ".git").exists():
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "-c", "user.name=issue2pr", "-c", "user.email=issue2pr@localhost",
            "commit", "-q", "-m", "baseline", "--allow-empty")


def working_diff(root: Path) -> str:
    """Diff of the working tree against HEAD, including new (untracked) files."""
    git(root, "add", "-A", "--intent-to-add", check=False)
    return git(root, "diff", "HEAD", check=False)


def slug(text: str, max_len: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:max_len].rstrip("-") or "fix"


@dataclass
class GitHubIssue:
    repo: str
    number: int
    title: str
    body: str
    labels: list[str] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    url: str = ""


class GitHub:
    """Uses the authenticated ``gh`` CLI so no token handling lives in this code."""

    def fetch_issue(self, repo: str, number: int) -> GitHubIssue:
        out = _run(["gh", "issue", "view", str(number), "--repo", repo,
                    "--json", "title,body,labels,comments,url,state"])
        d = json.loads(out)
        if d.get("state") == "CLOSED":
            raise GitError(f"issue #{number} is closed")
        return GitHubIssue(
            repo=repo, number=number, title=d["title"], body=d.get("body") or "",
            labels=[l["name"] for l in d.get("labels", [])],
            comments=[c.get("body", "") for c in d.get("comments", [])],
            url=d.get("url", ""),
        )

    def clone(self, repo: str, dest: Path) -> Path:
        _run(["gh", "repo", "clone", repo, str(dest), "--", "--depth", "50"])
        return dest

    def open_pr(self, root: Path, repo: str, issue: GitHubIssue, title: str, body: str,
                draft: bool = True) -> str:
        branch = f"issue2pr/{issue.number}-{slug(issue.title)}"
        base = git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
        git(root, "checkout", "-q", "-b", branch)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", f"{title}\n\nFixes #{issue.number}")
        git(root, "push", "-q", "-u", "origin", branch)
        argv = ["gh", "pr", "create", "--repo", repo, "--base", base, "--head", branch,
                "--title", title, "--body", f"{body}\n\nCloses #{issue.number}\n\n_Opened by issue2pr._"]
        if draft:
            argv.append("--draft")
        return _run(argv, cwd=root).strip()
