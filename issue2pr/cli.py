"""Command line entry point: ``issue2pr solve | local | bench``."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from .agent import AgentConfig, AgentResult, CodingAgent, Issue
from .gitops import GitHub, ensure_repo
from .llm import DEFAULT_MODEL, AnthropicLLM
from .sandbox import DockerRunner, LocalRunner, Runner
from .tools import Workspace


def make_runner(kind: str, image: str) -> Runner:
    if kind == "docker":
        return DockerRunner(image=image)
    return LocalRunner()


def detect_test_command(root: Path) -> str:
    if (root / "package.json").exists() and not (root / "pyproject.toml").exists():
        return "npm test"  # note: add 'npm' to the allow-list if you use this
    return "pytest -q"


def save_run(result: AgentResult, out_dir: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = out_dir / stamp
    d.mkdir(parents=True, exist_ok=True)
    (d / "result.json").write_text(json.dumps(result.to_json(), indent=2, default=str))
    (d / "transcript.json").write_text(json.dumps(result.transcript, indent=2, default=str))
    (d / "diff.patch").write_text(result.diff)
    return d


def common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--model", default=DEFAULT_MODEL, help=f"Anthropic model id (default {DEFAULT_MODEL})")
    p.add_argument("--runner", choices=["local", "docker"], default="local",
                   help="Where commands run. Use docker for untrusted repos.")
    p.add_argument("--image", default="issue2pr-sandbox:latest", help="Docker image for --runner docker")
    p.add_argument("--test-command", default=None, help="Defaults to 'pytest -q'")
    p.add_argument("--max-steps", type=int, default=40)
    p.add_argument("--no-review", action="store_true", help="Skip the self-review step")
    p.add_argument("--runs-dir", default="runs", help="Where to save result.json / transcript / diff")


def cmd_solve(a: argparse.Namespace) -> int:
    gh = GitHub()
    issue = gh.fetch_issue(a.repo, a.issue)
    print(f"Issue #{issue.number}: {issue.title}")
    work = Path(a.workdir or tempfile.mkdtemp(prefix="issue2pr-"))
    root = gh.clone(a.repo, work / "repo")
    ws = Workspace(root, make_runner(a.runner, a.image), test_command=a.test_command or detect_test_command(root))
    agent = CodingAgent(AnthropicLLM(model=a.model), ws,
                        AgentConfig(max_steps=a.max_steps, self_review=not a.no_review))
    result = agent.solve(Issue(issue.title, issue.body, issue.number, issue.comments))
    run_dir = save_run(result, Path(a.runs_dir))
    print(f"\nRun saved to {run_dir}")
    if result.status != "resolved":
        print(f"Not opening a PR: status={result.status}")
        return 1
    if a.dry_run:
        print("\n--dry-run: diff below, no PR opened\n")
        print(result.diff)
        return 0
    url = gh.open_pr(root, a.repo, issue, result.title, result.summary, draft=not a.ready)
    print(f"PR opened: {url}")
    return 0


def cmd_local(a: argparse.Namespace) -> int:
    src = Path(a.repo).resolve()
    if a.issue_file:
        text = Path(a.issue_file).read_text()
        title, _, body = text.partition("\n")
        issue = Issue(title.lstrip("# ").strip(), body)
    else:
        issue = Issue(a.title, a.body or "")
    if a.in_place:
        root = src
    else:
        root = Path(tempfile.mkdtemp(prefix="issue2pr-")) / src.name
        shutil.copytree(src, root, ignore=shutil.ignore_patterns(".venv", "venv", "node_modules", "__pycache__"))
    ensure_repo(root)
    ws = Workspace(root, make_runner(a.runner, a.image), test_command=a.test_command or detect_test_command(root))
    agent = CodingAgent(AnthropicLLM(model=a.model), ws,
                        AgentConfig(max_steps=a.max_steps, self_review=not a.no_review))
    result = agent.solve(issue)
    run_dir = save_run(result, Path(a.runs_dir))
    print(f"\nstatus: {result.status} | tests passed: {result.tests_passed} | run saved to {run_dir}")
    if result.diff:
        print("\n" + result.diff)
    if not a.in_place:
        print(f"(changes were made in a copy at {root}; use --in-place to edit {src} directly)")
    return 0 if result.status == "resolved" else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="issue2pr", description="Autonomous issue -> pull request agent")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("solve", help="Fix a GitHub issue and open a draft PR")
    s.add_argument("repo", help="owner/name")
    s.add_argument("issue", type=int)
    s.add_argument("--workdir", help="Where to clone (default: a temp dir)")
    s.add_argument("--dry-run", action="store_true", help="Don't push or open a PR; print the diff")
    s.add_argument("--ready", action="store_true", help="Open a ready-for-review PR instead of a draft")
    common_args(s)
    s.set_defaults(func=cmd_solve)

    l = sub.add_parser("local", help="Fix an issue described in a file/flags against a local repo")
    l.add_argument("--repo", required=True)
    g = l.add_mutually_exclusive_group(required=True)
    g.add_argument("--issue-file", help="Markdown file: first line is the title, rest is the body")
    g.add_argument("--title")
    l.add_argument("--body")
    l.add_argument("--in-place", action="store_true", help="Edit the repo directly instead of a temp copy")
    common_args(l)
    l.set_defaults(func=cmd_local)

    b = sub.add_parser("bench", help="Run the agent on the benchmark and score it with hidden tests")
    from .bench import add_bench_args  # local import keeps startup light
    add_bench_args(b)
    common_args(b)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
