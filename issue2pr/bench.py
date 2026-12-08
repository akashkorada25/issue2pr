"""SWE-bench-style evaluation harness.

Each task lives in ``bench/tasks/<id>/``::

    task.json        {"id", "title", "category", "difficulty"}
    issue.md         first line = issue title, rest = body (what the agent sees)
    repo/            the buggy project, with its visible tests
    hidden_tests/    tests the agent never sees; copied into repo/tests/ at grading time
    solution/        reference fix (files overlaid onto repo/), used by --oracle / --validate

A task counts as *resolved* when, after the agent finishes, the full test suite
(visible tests + hidden tests) passes. The hidden tests encode the issue's
expected behaviour, so editing the visible tests can't game the score.
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from .agent import AgentConfig, AgentResult, CodingAgent, Issue
from .gitops import ensure_repo, working_diff
from .llm import LLM, Usage
from .sandbox import LocalRunner, Runner
from .tools import Workspace

DEFAULT_TASKS_DIR = Path(__file__).resolve().parent.parent / "bench" / "tasks"


@dataclass
class Task:
    id: str
    title: str
    category: str
    difficulty: str
    path: Path

    @property
    def issue(self) -> Issue:
        text = (self.path / "issue.md").read_text()
        title, _, body = text.partition("\n")
        return Issue(title.lstrip("# ").strip(), body.strip())


def load_tasks(tasks_dir: Path, only: list[str] | None = None) -> list[Task]:
    tasks = []
    for d in sorted(p for p in tasks_dir.iterdir() if (p / "task.json").exists()):
        meta = json.loads((d / "task.json").read_text())
        if only and meta["id"] not in only:
            continue
        tasks.append(Task(meta["id"], meta["title"], meta.get("category", ""), meta.get("difficulty", ""), d))
    return tasks


def _overlay(src: Path, dst: Path) -> None:
    for f in src.rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts:
            target = dst / f.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)


def prepare(task: Task, base: Path) -> Path:
    root = base / task.id
    shutil.copytree(task.path / "repo", root, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    ensure_repo(root)
    return root


def grade(task: Task, root: Path, runner: Runner) -> tuple[bool, str]:
    """Copy hidden tests in and run the whole suite."""
    _overlay(task.path / "hidden_tests", root / "tests")
    res = runner.run("pytest -q -p no:cacheprovider", root, timeout=300)
    return res.returncode == 0, res.render()


@dataclass
class TaskRun:
    task_id: str
    category: str
    difficulty: str
    attempt: int
    resolved: bool
    agent_status: str
    steps: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    duration_s: float
    changed_files: list[str]
    grade_output: str
    diff: str


AgentFactory = Callable[[Workspace], CodingAgent]


def run_task(task: Task, attempt: int, runner: Runner, make_llm: Callable[[], LLM] | None,
             config: AgentConfig, oracle: bool = False, quiet: bool = False) -> TaskRun:
    with tempfile.TemporaryDirectory(prefix="i2p-bench-") as tmp:
        root = prepare(task, Path(tmp))
        t0 = time.time()
        if oracle:
            _overlay(task.path / "solution", root)
            result = AgentResult(status="oracle", changed_files=[], usage=Usage())
        else:
            ws = Workspace(root, runner, test_command="pytest -q -p no:cacheprovider")
            agent = CodingAgent(make_llm(), ws, config, log=(lambda _m: None) if quiet else
                                (lambda m: print(f"  [{task.id}] {m}")))
            result = agent.solve(task.issue)
        diff = working_diff(root)
        resolved, out = grade(task, root, runner)
        return TaskRun(
            task_id=task.id, category=task.category, difficulty=task.difficulty, attempt=attempt,
            resolved=resolved, agent_status=result.status, steps=result.steps, tool_calls=result.tool_calls,
            input_tokens=result.usage.input_tokens, output_tokens=result.usage.output_tokens,
            duration_s=round(time.time() - t0, 2), changed_files=result.changed_files,
            grade_output=out[-3000:], diff=diff,
        )


def validate_task(task: Task, runner: Runner) -> tuple[bool, str]:
    """A well-formed task: hidden tests FAIL on the original repo and PASS with the reference fix."""
    with tempfile.TemporaryDirectory(prefix="i2p-validate-") as tmp:
        root = prepare(task, Path(tmp))
        visible = runner.run("pytest -q -p no:cacheprovider", root, timeout=300)
        if visible.returncode != 0:
            return False, "visible tests should pass on the original repo"
        before, _ = grade(task, root, runner)
        if before:
            return False, "hidden tests already pass before the fix (task is trivial)"
    with tempfile.TemporaryDirectory(prefix="i2p-validate-") as tmp:
        root = prepare(task, Path(tmp))
        _overlay(task.path / "solution", root)
        after, out = grade(task, root, runner)
        if not after:
            return False, "reference solution does not pass hidden tests:\n" + out[-1500:]
    return True, "ok"


def summarize(runs: list[TaskRun], label: str) -> str:
    n = len(runs)
    solved = sum(r.resolved for r in runs)
    tasks = sorted({r.task_id for r in runs})
    lines = [f"# issue2pr benchmark: {label}", "",
             f"**Resolved: {solved}/{n} ({100 * solved / max(n, 1):.0f}%)**", ""]
    if runs and any(r.input_tokens for r in runs):
        lines += [f"- median steps: {statistics.median(r.steps for r in runs):.0f}",
                  f"- median tool calls: {statistics.median(r.tool_calls for r in runs):.0f}",
                  f"- total tokens: {sum(r.input_tokens for r in runs):,} in / {sum(r.output_tokens for r in runs):,} out",
                  f"- median wall time: {statistics.median(r.duration_s for r in runs):.1f}s", ""]
    lines += ["| task | category | difficulty | resolved | agent status | steps | files changed |",
              "|---|---|---|---|---|---|---|"]
    for tid in tasks:
        rs = [r for r in runs if r.task_id == tid]
        ok = sum(r.resolved for r in rs)
        r0 = rs[0]
        lines.append(f"| {tid} | {r0.category} | {r0.difficulty} | {ok}/{len(rs)} | "
                     f"{', '.join(sorted({r.agent_status for r in rs}))} | "
                     f"{statistics.median(r.steps for r in rs):.0f} | {', '.join(r0.changed_files) or '-'} |")
    by_cat: dict[str, list[TaskRun]] = {}
    for r in runs:
        by_cat.setdefault(r.category, []).append(r)
    lines += ["", "| category | resolved |", "|---|---|"]
    for c, rs in sorted(by_cat.items()):
        lines.append(f"| {c} | {sum(r.resolved for r in rs)}/{len(rs)} |")
    return "\n".join(lines) + "\n"


def add_bench_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--tasks-dir", default=str(DEFAULT_TASKS_DIR))
    p.add_argument("--tasks", nargs="*", help="Only run these task ids")
    p.add_argument("--repeats", type=int, default=1, help="Attempts per task (reports pass rate across attempts)")
    p.add_argument("--oracle", action="store_true", help="Apply reference solutions instead of calling the model")
    p.add_argument("--validate", action="store_true", help="Check every task is well-formed, then exit")
    p.add_argument("--out", default="bench/results")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_bench)


def cmd_bench(a: argparse.Namespace) -> int:
    from .cli import make_runner
    from .llm import AnthropicLLM

    runner = make_runner(a.runner, a.image) if hasattr(a, "runner") else LocalRunner()
    tasks = load_tasks(Path(a.tasks_dir), a.tasks)
    if not tasks:
        print("no tasks found")
        return 1

    if a.validate:
        bad = 0
        for t in tasks:
            ok, msg = validate_task(t, runner)
            bad += not ok
            print(f"{'OK  ' if ok else 'FAIL'} {t.id}: {msg}")
        return 1 if bad else 0

    config = AgentConfig(max_steps=getattr(a, "max_steps", 40), self_review=not getattr(a, "no_review", False))
    make_llm = None if a.oracle else (lambda: AnthropicLLM(model=a.model))
    label = "oracle" if a.oracle else a.model
    runs: list[TaskRun] = []
    for t in tasks:
        for k in range(1, a.repeats + 1):
            print(f"> {t.id} (attempt {k})")
            r = run_task(t, k, runner, make_llm, config, oracle=a.oracle, quiet=a.quiet)
            print(f"  {'RESOLVED' if r.resolved else 'failed'} | agent={r.agent_status} steps={r.steps}")
            runs.append(r)

    out = Path(a.out) / f"{datetime.now():%Y%m%d-%H%M%S}-{label.replace('/', '_')}"
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "runs.jsonl", "w") as f:
        for r in runs:
            f.write(json.dumps(r.__dict__) + "\n")
    # Flat records (input / output / score) that are easy to load into an eval tool such as EvalForge.
    with open(out / "eval_records.jsonl", "w") as f:
        for r in runs:
            task = next(t for t in tasks if t.id == r.task_id)
            f.write(json.dumps({"id": f"{r.task_id}#{r.attempt}", "input": task.issue.render(), "output": r.diff,
                                "score": 1.0 if r.resolved else 0.0,
                                "metadata": {"model": label, "category": r.category, "difficulty": r.difficulty,
                                             "steps": r.steps, "input_tokens": r.input_tokens,
                                             "output_tokens": r.output_tokens}}) + "\n")
    summary = summarize(runs, label)
    (out / "summary.md").write_text(summary)
    print("\n" + summary)
    print(f"Results written to {out}")
    return 0
