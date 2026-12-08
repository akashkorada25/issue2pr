"""The agent loop: explore -> reproduce -> edit -> test -> self-review -> finish."""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .gitops import working_diff
from .llm import LLM, LLMError, Usage
from .sandbox import truncate
from .tools import TOOL_SCHEMAS, ToolError, Workspace

SYSTEM_PROMPT = """You are issue2pr, an autonomous software engineer. You fix one GitHub issue in the repository \
you are given and stop.

How to work:
1. Explore: list files, search for the symbols mentioned in the issue, and read the relevant code.
2. Reproduce: when practical, confirm the bug (for example with `python -c ...` or by running the related tests).
3. Fix the root cause with the smallest correct change. Match the existing style. Don't refactor unrelated code.
4. Add or update a regression test that fails without your fix and passes with it.
5. Run the full test suite with run_command. Iterate until it passes.
6. Call `finish` with a concise PR title (imperative mood, <= 72 chars) and a markdown body with sections \
"Root cause", "Fix" and "Testing".

Rules:
- Only use the provided tools. Run one command at a time; pipes and redirects are blocked.
- Never modify tests just to make them pass unless the issue says the test itself is wrong.
- Never touch .git, CI configuration or dependency lock files unless the issue requires it.
- If the issue is ambiguous, pick the most reasonable interpretation and explain it in the PR body.
"""

REVIEW_PROMPT = """You are a strict senior reviewer. Review the diff below, which is meant to fix the issue. \
Check: does it fix the root cause (not just the symptom)? Is there a regression test? Any bugs, edge cases, \
or unrelated changes? Respond with ONLY a JSON object:
{"verdict": "approve" | "request_changes", "comments": "specific, actionable feedback"}
Approve if the change is correct and reasonably minimal, even if you'd style it differently."""


@dataclass
class Issue:
    title: str
    body: str
    number: int | None = None
    comments: list[str] = field(default_factory=list)

    def render(self) -> str:
        head = f"Issue #{self.number}: {self.title}" if self.number else f"Issue: {self.title}"
        parts = [head, "", self.body.strip() or "(no description)"]
        for i, c in enumerate(self.comments, 1):
            parts += ["", f"Comment {i}:", c.strip()]
        return "\n".join(parts)


@dataclass
class AgentConfig:
    max_steps: int = 40            # LLM turns
    max_finish_attempts: int = 3   # times we bounce a `finish` because tests fail
    self_review: bool = True
    max_review_rounds: int = 1
    max_tokens: int = 4096


@dataclass
class AgentResult:
    status: str  # resolved | tests_failing | step_limit | gave_up | no_changes | error
    title: str = ""
    summary: str = ""
    changed_files: list[str] = field(default_factory=list)
    diff: str = ""
    steps: int = 0
    tool_calls: int = 0
    usage: Usage = field(default_factory=Usage)
    tests_passed: bool = False
    test_output: str = ""
    review: dict[str, Any] | None = None
    duration_s: float = 0.0
    error: str = ""
    transcript: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self, include_transcript: bool = False) -> dict[str, Any]:
        d = asdict(self)
        if not include_transcript:
            d.pop("transcript")
        return d


def _tests_ok(returncode: int) -> bool:
    # pytest exit code 5 = "no tests collected": nothing failed, so don't block on it.
    return returncode in (0, 5)


class CodingAgent:
    def __init__(self, llm: LLM, workspace: Workspace, config: AgentConfig | None = None,
                 log: Callable[[str], None] = print) -> None:
        self.llm = llm
        self.ws = workspace
        self.cfg = config or AgentConfig()
        self.log = log
        self.usage = Usage()

    # -- helpers -----------------------------------------------------------
    def _llm(self, **kw):
        resp = self.llm.create(max_tokens=self.cfg.max_tokens, **kw)
        self.usage.add(resp.usage)
        return resp

    def _initial_message(self, issue: Issue, baseline_ok: bool, baseline_out: str) -> str:
        files = self.ws.list_files()
        file_lines = files.splitlines()
        if len(file_lines) > 200:
            files = "\n".join(file_lines[:200]) + f"\n... ({len(file_lines) - 200} more, use list_files)"
        baseline = ("The test suite currently passes." if baseline_ok else
                    "The test suite currently FAILS (this may be the bug, or pre-existing):\n"
                    + truncate(baseline_out, 3000))
        return (f"{issue.render()}\n\n---\nRepository files:\n{files}\n\n"
                f"Test command: `{self.ws.test_command}`\n{baseline}\n\n"
                "Fix this issue. Start by exploring the relevant code.")

    def _review(self, issue: Issue, diff: str) -> dict[str, Any]:
        resp = self._llm(
            system=REVIEW_PROMPT,
            messages=[{"role": "user", "content": f"{issue.render()}\n\n--- DIFF ---\n{truncate(diff, 20000)}"}],
        )
        m = re.search(r"\{.*\}", resp.text, re.DOTALL)
        try:
            data = json.loads(m.group()) if m else {}
        except json.JSONDecodeError:
            data = {}
        verdict = data.get("verdict", "approve")
        return {"verdict": verdict if verdict in ("approve", "request_changes") else "approve",
                "comments": str(data.get("comments", resp.text))[:4000]}

    # -- main loop ---------------------------------------------------------
    def solve(self, issue: Issue) -> AgentResult:
        t0 = time.time()
        base = self.ws.run_tests()
        self.log(f"baseline tests: {'pass' if _tests_ok(base.returncode) else 'FAIL'}")
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": self._initial_message(issue, _tests_ok(base.returncode), base.render())}
        ]
        result = AgentResult(status="step_limit")
        finish_attempts = review_rounds = nudges = tool_calls = 0
        done = False

        try:
            for step in range(1, self.cfg.max_steps + 1):
                result.steps = step
                resp = self._llm(system=SYSTEM_PROMPT, messages=messages, tools=TOOL_SCHEMAS)
                messages.append({"role": "assistant", "content": resp.content})
                if resp.text.strip():
                    self.log(f"[{step}] {resp.text.strip()[:200]}")

                calls = resp.tool_calls
                if not calls:
                    nudges += 1
                    if nudges > 2:
                        result.status = "gave_up"
                        break
                    messages.append({"role": "user", "content":
                                     "Keep going using the tools. Call `finish` once the fix is done and tests pass."})
                    continue

                tool_results = []
                finish_call = None
                for call in calls:
                    tool_calls += 1
                    if call["name"] == "finish":
                        finish_call = call
                        continue
                    self.log(f"[{step}] {call['name']} {json.dumps(call['input'])[:160]}")
                    try:
                        out, is_err = self.ws.call(call["name"], call["input"]), False
                    except ToolError as e:
                        out, is_err = f"Error: {e}", True
                    tool_results.append({"type": "tool_result", "tool_use_id": call["id"],
                                         "content": out, "is_error": is_err})

                if finish_call:
                    feedback, done = self._handle_finish(issue, finish_call, result,
                                                         finish_attempts, review_rounds)
                    if not done:
                        if feedback.startswith("REVIEW:"):
                            review_rounds += 1
                        else:
                            finish_attempts += 1
                    tool_results.append({"type": "tool_result", "tool_use_id": finish_call["id"],
                                         "content": feedback, "is_error": not done})
                messages.append({"role": "user", "content": tool_results})
                if done or result.status in ("tests_failing", "no_changes"):
                    break
        except LLMError as e:
            result.status, result.error = "error", str(e)

        result.tool_calls = tool_calls
        result.changed_files = sorted(self.ws.changed_files)
        result.diff = working_diff(self.ws.root) if (self.ws.root / ".git").exists() else ""
        if not done and result.status not in ("error", "gave_up", "tests_failing", "no_changes"):
            result.status = "step_limit"
        # Always report the final state of the test suite, whatever happened.
        final = self.ws.run_tests()
        result.tests_passed = _tests_ok(final.returncode)
        result.test_output = truncate(final.render(), 4000)
        result.usage = self.usage
        result.duration_s = round(time.time() - t0, 2)
        result.transcript = messages
        self.log(f"status={result.status} steps={result.steps} tests_passed={result.tests_passed} "
                 f"tokens={self.usage.input_tokens}+{self.usage.output_tokens}")
        return result

    def _handle_finish(self, issue: Issue, call: dict[str, Any], result: AgentResult,
                       finish_attempts: int, review_rounds: int) -> tuple[str, bool]:
        """Returns (feedback for the model, done?)."""
        if not self.ws.changed_files:
            if finish_attempts + 1 >= self.cfg.max_finish_attempts:
                result.status = "no_changes"
            return "You haven't changed any files yet. Make the fix before calling finish.", False

        tests = self.ws.run_tests()
        self.log(f"finish requested -> tests {'pass' if _tests_ok(tests.returncode) else 'FAIL'}")
        if not _tests_ok(tests.returncode):
            if finish_attempts + 1 >= self.cfg.max_finish_attempts:
                result.status = "tests_failing"
                return "Tests still fail; giving up.", False
            return ("The test suite fails, so the PR can't be opened yet. Fix the failures and call finish again.\n"
                    + tests.render()), False

        if self.cfg.self_review and review_rounds < self.cfg.max_review_rounds:
            review = self._review(issue, working_diff(self.ws.root))
            result.review = review
            self.log(f"self-review: {review['verdict']}")
            if review["verdict"] == "request_changes":
                return ("REVIEW: A reviewer requested changes. Address them (or explain in the PR body why not), "
                        f"re-run the tests, then call finish again.\n\n{review['comments']}"), False

        result.status = "resolved"
        result.title = str(call["input"].get("title", "")).strip()[:120] or f"Fix: {issue.title}"[:120]
        result.summary = str(call["input"].get("summary", "")).strip()
        return "Accepted. The PR will be opened.", True
